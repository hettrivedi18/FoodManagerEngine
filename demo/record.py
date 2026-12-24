"""Record the demo video, with narration and captions, from demo/script.md.

    pip install -r demo/requirements.txt && playwright install chromium     (once; also needs ffmpeg)
    python demo/record.py                 # rebuilds demo/pizzo-demo.mp4
    python demo/record.py --only sick     # one scene, to demo/build/ (see SCENES)

If demo/music.mp3 exists, it plays under the narration, 10 dB quieter.

It uses its own demo databases and web servers, so pizzo.db is never touched. Each step stays on screen
as long as its narration plus a short pause. The scenes are recorded at the same time.

HIDE_DEMO_BANNER=true hides the app's "Demo mode" banner. This file sets it, only for its own temporary
servers, and puts "Demo data" on every picture instead. Never set it anywhere else: the app would show demo
data without saying so. It's off by default, isn't read from .env, and logs a warning when it's on.
"""
import argparse
import base64
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import wave
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from functools import partial
from html import escape
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:  # the tests import this file without it
    expect = sync_playwright = None
from sqlalchemy import delete, select

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from fme.db import make_engine, shop_session  # noqa: E402
from fme.forecast import latest_tests  # noqa: E402
from fme.models import Base, DailySale, MenuItem, User  # noqa: E402
from fme.security import set_password  # noqa: E402
from fme.seed import DEMO_NOW, seed  # noqa: E402
from fme.web.forms import show_number2  # noqa: E402

BUILD, VOICES, VIDEO = HERE / "build", HERE / "voices", HERE / "pizzo-demo.mp4"
MUSIC = HERE / "music.mp3"            # optional
VOICE_LOUDNESS, MUSIC_LOUDNESS = -16, -26   # LUFS: the music is 10 dB quieter
VOICE = "en_US-ljspeech-medium"     # trained on public domain recordings
MAX_SECONDS = 120
LEAD, PAUSE = 0.25, 0.6             # quiet before and after each line, in seconds
DEMO_NOTE = "Demo data"             # on every picture, because the app's own banner is hidden
PASSWORD = "sample-shop-password"   # only for the temporary databases
SOUNDS = [(r"\bSous\b", "Soo"), (r"\$(\d+)", r"\1 dollars"), (r"%", " percent"),
          (r"\b(\d+)\.00\b", r"\1")]  # how the voice should say it

WIDTH, HEIGHT, STRIP, FPS = 1920, 1080, 120, 30     # the caption strip is below the app, never over it
WIDE = {"window": (1280, 640), "scale": 1.5, "at": (0, 0), "size": (1920, 960)}
PHONE = {"window": (375, 667), "scale": 2, "at": (712, 40), "size": (496, 882)}


@dataclass
class Card:
    """The badges, with no screen recording."""
    label: str                      # "pizzo", or "both" for the end
    shape: dict = None
    last: Path = None


@dataclass
class Step:
    name: str
    begins: float
    ends: float = 0
    frames: list = field(default_factory=list)  # [(time, Screen or Card, picture)]

    def parts(self):
        """[(screen, [(time, picture)])]: a new part each time the picture's shape or label changes."""
        found = []
        for at, screen, picture in self.frames:
            if not found or (found[-1][0].shape, found[-1][0].label) != (screen.shape, screen.label):
                found.append((screen, []))
            found[-1][1].append((at, picture))
        return found


def run(*command):
    done = subprocess.run([str(part) for part in command], capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"{command[0]} failed:\n{done.stderr[-2000:]}")
    return done.stdout + done.stderr


# ---------- Script and voice ----------

def read_script(numbers):
    """{step: its line}, with {pick} and {weekday} filled in from `numbers`."""
    lines = re.findall(r"^\d+\. (.+)$", (HERE / "script.md").read_text(), re.M)
    names = [*(name for scene in SCENES.values() for name in scene.steps), "closing"]
    if len(lines) != len(names):
        raise SystemExit(f"script.md needs {len(names)} numbered lines, for: {', '.join(names)}")
    return {name: line.format(**numbers) for name, line in zip(names, lines)}


def spoken(text):
    for pattern, sound in SOUNDS:
        text = re.sub(pattern, sound, text)
    return text


def load_piper():
    """The Piper voice, downloaded on first use, or None if it can't be used."""
    try:
        from piper_tts import PiperVoice
    except ImportError:
        try:
            from piper import PiperVoice
        except ImportError:
            print("Piper isn't installed, so macOS `say` reads the script.")
            return None
    model = VOICES / f"{VOICE}.onnx"
    if not (model.exists() and model.with_suffix(".onnx.json").exists()):
        import certifi  # some Python installs can't find the system's certificates
        print(f"Downloading the voice {VOICE} (about 60 MB)...")
        VOICES.mkdir(exist_ok=True)
        done = subprocess.run([sys.executable, "-m", "piper.download_voices", VOICE, "--download-dir", str(VOICES)],
                              env={**os.environ, "SSL_CERT_FILE": certifi.where()}, capture_output=True, text=True)
        if done.returncode:
            model.unlink(missing_ok=True)  # never leave half a file behind
            print(f"The voice couldn't be downloaded, so macOS `say` reads the script.\n{done.stderr[-300:]}")
            return None
    return PiperVoice.load(str(model))


def record_voice(lines):
    """One WAV per line. Returns {step: seconds}."""
    voice, seconds = load_piper(), {}
    if voice is None and not shutil.which("say"):
        raise SystemExit("Install piper-tts (see demo/requirements.txt), or run this on a Mac.")
    for name, text in lines.items():
        path = BUILD / f"{name}.wav"
        if voice:
            with wave.open(str(path), "wb") as out:
                voice.synthesize_wav(spoken(text), out)
        else:
            run("say", "-o", path, "--file-format=WAVE", "--data-format=LEI16@22050", spoken(text))
        with wave.open(str(path)) as clip:
            seconds[name] = clip.getnframes() / clip.getframerate()
    return seconds


# ---------- The app ----------

def accuracy_numbers(session):
    """The two numbers the narration quotes, as the app's accuracy table shows them."""
    tests = latest_tests(session)
    [used] = [test for test in tests if test.used]
    [weekday] = [test for test in tests if test.method == "weekday" and not test.top_down]
    return {"pick": show_number2(used.pick_size_mae), "weekday": show_number2(weekday.size_mae)}


def make_shop(path):
    """The demo shop, with passwords, and the sales file for the upload scene. Returns (its id, its accuracy)."""
    engine = make_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    shop = seed(engine, demo=True)
    with shop_session(engine, shop) as session:
        for user in session.scalars(select(User)):
            set_password(session, user, PASSWORD)
        sales = session.execute(select(DailySale.sold_on, MenuItem.name, DailySale.quantity).join(
            MenuItem, MenuItem.id == DailySale.menu_item_id).where(
            DailySale.sold_on > DEMO_NOW.date() - timedelta(days=121)).order_by(DailySale.sold_on, MenuItem.id)).all()
        numbers = accuracy_numbers(session)
        session.commit()
    rows = [f"{day},{name.split()[1]},{name.split()[0]},{quantity}" for day, name, quantity in sales]
    (BUILD / "pizzo-sales.csv").write_text("\n".join(["date,item,size,quantity", *rows]) + "\n")
    engine.dispose()
    return shop, numbers


def forget_old_sales(path, shop):
    """Take out the file's first 30 days, so uploading it adds something. It puts back the same numbers."""
    engine = make_engine(f"sqlite:///{path}")
    with shop_session(engine, shop) as session:
        first = DEMO_NOW.date() - timedelta(days=120)
        session.execute(delete(DailySale).where(DailySale.sold_on.between(first, first + timedelta(days=29))))
        session.commit()
    engine.dispose()


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def app_settings(database, url):
    return {"PIZZO_DB_URL": f"sqlite:///{database}", "SECRET_KEY": secrets.token_hex(32), "COOKIE_SECURE": "false",
            "BASE_URL": url, "MAIL_BACKEND": "outbox", "HIDE_DEMO_BANNER": "true"}


@contextmanager
def web_app(database, log):
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    env = {**os.environ, **app_settings(database, url)}
    with open(log, "w") as out:
        server = subprocess.Popen([sys.executable, "-m", "flask", "--app", "fme.web", "run", "-p", str(port)],
                                  cwd=ROOT, env=env, stdout=out, stderr=out)
        try:
            for _ in range(150):
                try:
                    urllib.request.urlopen(f"{url}/login", timeout=1)
                    break
                except OSError:
                    time.sleep(0.2)
            else:
                raise RuntimeError(f"The web app didn't start. See {log}")
            yield url
        finally:
            server.terminate()
            server.wait()


@contextmanager
def sample_site(app_url, folder):
    """A small website on its own address that uses the real embed script."""
    folder.mkdir()
    (folder / "index.html").write_text((HERE / "site" / "index.html").read_text().replace("{{APP}}", app_url))

    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=folder))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/"
    finally:
        server.shutdown()


# ---------- Recording ----------

CURSOR = """addEventListener('DOMContentLoaded', () => {
  const dot = document.createElement('div'), [x, y] = (sessionStorage.dot || '-50,-50').split(',');
  dot.style.cssText = `position:fixed;z-index:99999;pointer-events:none;width:22px;height:22px;margin:-11px 0 0 -11px;
    border-radius:50%;background:rgba(242,179,61,.55);border:2px solid #1F2A24;transition:transform .15s;left:${x}px;top:${y}px`;
  document.body.append(dot);
  addEventListener('mousemove', e => { dot.style.left = e.clientX + 'px'; dot.style.top = e.clientY + 'px';
    sessionStorage.dot = e.clientX + ',' + e.clientY; }, true);
  addEventListener('mousedown', () => dot.style.transform = 'scale(.6)', true);
  addEventListener('mouseup', () => dot.style.transform = '', true);
});"""


class Screen:
    """One person's browser window. Every picture it draws goes to the stage while it's shown."""

    def __init__(self, stage, shape, label=""):
        self.stage, self.shape, self.label, self.last = stage, shape, label, None
        width, height = shape["window"]
        self.browser = stage.play.chromium.launch(args=[
            f"--force-device-scale-factor={shape['scale']}", f"--window-size={width},{height}"])
        context = self.browser.new_context(no_viewport=True, locale="en-US")
        context.add_init_script(CURSOR)
        self.page = context.new_page()
        size = self.page.evaluate("[innerWidth, innerHeight]")
        if size != [width, height]:
            raise RuntimeError(f"The window is {size}, not {[width, height]}.")
        self.wire = context.new_cdp_session(self.page)
        self.wire.on("Page.screencastFrame", self.draw)
        self.wire.send("Page.startScreencast", {"format": "jpeg", "quality": 92})

    def draw(self, event):
        self.wire.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]})
        self.last = self.stage.save(base64.b64decode(event["data"]))
        if self.stage.shown is self:
            self.stage.frames.append((event["metadata"]["timestamp"], self, self.last))

    def go(self, path):
        self.page.goto(path if path.startswith("http") else self.stage.url + path)
        self.page.evaluate("document.fonts.ready")

    def sign_in(self, name):
        self.go("/login")
        self.page.fill("#email", f"{name}@pizzo.example")
        self.page.fill("#password", PASSWORD)
        self.page.click(".submit")
        self.page.wait_for_url(lambda url: "/login" not in url)

    def rest(self, seconds):
        self.page.wait_for_timeout(seconds * 1000)

    def look(self, target, *texts, seconds=0.8):
        """Glide to something, and stop the recording if it doesn't show what the narration says."""
        target = self.page.locator(target).first if isinstance(target, str) else target
        for text in texts:
            expect(target).to_contain_text(text)
        target.evaluate("""(node, ms) => {
          const box = node.getBoundingClientRect(), from = scrollY, began = performance.now();
          const to = from + box.top - Math.max(20, (innerHeight - box.height) / 2);
          const move = now => { const t = Math.min((now - began) / ms, 1);
            scrollTo(0, from + (to - from) * (t < .5 ? 2 * t * t : 1 - 2 * (1 - t) ** 2)); if (t < 1) requestAnimationFrame(move); };
          requestAnimationFrame(move); }""", seconds * 1000)
        self.rest(seconds + 0.1)
        return target

    def click(self, target):
        target = self.page.locator(target).first if isinstance(target, str) else target
        box = target.bounding_box()
        if box["y"] < 0 or box["y"] + box["height"] > self.shape["window"][1] - 10:
            box = self.look(target).bounding_box()
        self.page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=18)
        self.rest(0.25)
        self.page.mouse.down()
        self.rest(0.12)
        self.page.mouse.up()

    def point(self, target):
        box = target.bounding_box()
        self.page.mouse.move(box["x"] + box["width"] * 0.7, box["y"] + box["height"] / 2, steps=25)

    def type(self, target, text, delay=55):
        self.click(target)
        self.page.keyboard.press("ControlOrMeta+A")
        self.page.keyboard.type(text, delay=delay)

    def button(self, name):
        return self.page.get_by_role("button", name=name).first


class Stage:
    """Records one scene as steps."""

    def __init__(self, play, url, folder, seconds):
        self.play, self.url, self.folder, self.seconds = play, url, folder, seconds
        self.shown, self.frames, self.steps, self.count, self.site = None, [], [], 0, None

    def save(self, picture):
        self.count += 1
        path = self.folder / f"{self.count:05}.jpg"
        path.write_bytes(picture)
        return path

    def show(self, screen):
        self.shown = screen
        if screen.last is None and screen.shape:
            screen.rest(0.3)
        self.frames.append((time.time(), screen, screen.last))

    @contextmanager
    def step(self, name, screen, clock=None):
        """Everything done inside is filmed. It lasts at least as long as the narration.

        `clock` is a Screen to wait with when the step starts on a card.
        """
        self.frames = []
        self.show(screen)
        step = Step(name, self.frames[0][0])
        yield
        left = step.begins + LEAD + self.seconds[name] + PAUSE - time.time()
        (clock or self.shown).rest(max(left, 0.3))
        step.ends, step.frames = time.time(), self.frames
        self.steps.append(step)


def pitch(stage):
    login, today = Screen(stage, WIDE), Screen(stage, WIDE)
    today.sign_in("maria")
    with stage.step("bet", Card("pizzo"), clock=login):
        login.rest(2.2)
        login.go("/login")  # Sous waves when the page opens
        stage.show(login)
        login.rest(1.5)
        login.type("#email", "maria@pizzo.example", delay=45)
    with stage.step("waste", today):
        today.look(".panel.sales", seconds=2)
        today.rest(1.6)
    with stage.step("tools", today):
        today.look(".panel.cheese", seconds=1.8)
    with stage.step("asked", login):
        login.type("#password", PASSWORD, delay=50)
        login.rest(0.5)
        login.page.keyboard.press("Enter")  # clicking Sign in would scroll Sous off the screen
        login.page.wait_for_url("**/today")
        login.rest(0.8)


def morning(stage):
    maria = Screen(stage, WIDE)
    page = maria.page
    maria.sign_in("maria")
    with stage.step("meet", maria):
        maria.rest(1)
    with stage.step("nine", maria):
        maria.look(page.locator(".items li", has_text="Queen City Supply bill"), seconds=2.5)
    maria.look("body")
    with stage.step("dough", maria):
        maria.click(page.locator(".side").get_by_role("link", name="Dough plan"))
        page.wait_for_url("**/dough")
        maria.look(".panel.dough", "+44% large pies", "Bills home game", "123", "40", "Sun, Nov 22")
    maria.go("/today")
    maria.look(".panel.dough")
    with stage.step("cheese", maria):
        maria.look(".cheese", "+18 lb", "about $47")


def deal(stage):
    maria = Screen(stage, WIDE)
    page, website = maria.page, Screen(stage, WIDE)
    maria.sign_in("maria")
    maria.go("/deals/new")
    maria.type("#title", "2 large pepperoni for $30", delay=0)
    maria.type(page.get_by_label("Large pepperoni"), "2")
    maria.type("#price", "30")
    maria.click(maria.button("Save and check profit"))
    page.wait_for_url(re.compile(r"/deals/\d+$"))
    with stage.step("deal", maria):
        maria.look(page.locator("section", has_text="Profit check").first, "$30.00", "27.1%", "20.3%", "Left after food")
        maria.rest(2.4)
        maria.click(maria.button("Go live"))
        maria.look(page.locator("li", has_text="2 large pepperoni for $30"), "Live")
        maria.rest(0.6)
        website.go(stage.site)
        website.page.get_by_text("2 large pepperoni for $30").wait_for()
        stage.show(website)
        website.rest(2)


def sick(stage):
    dee, sam = Screen(stage, PHONE, "Dee's phone"), Screen(stage, PHONE, "Sam's phone")
    maria = Screen(stage, WIDE)
    dee.sign_in("dee")
    dee.go("/my-requests")
    dee.page.get_by_text("Call in sick", exact=True).first.click()
    shift = dee.page.locator("#sick-shift")
    shift.select_option(label=shift.locator("option", has_text="Sat, Nov 21").inner_text())
    sam.sign_in("sam")
    maria.sign_in("maria")
    with stage.step("sick", dee):
        dee.rest(1)
        dee.click(dee.button("Call in sick"))
        expect(dee.page.get_by_text("Your manager can see you're sick")).to_be_visible()
        dee.rest(1.2)
        sam.go("/my-shifts")
        sam.look("section[aria-labelledby=open-h]", "Sat, Nov 21, 2 PM – 10 PM", "Oven", seconds=0.1)
        stage.show(sam)
        sam.rest(1.2)
        sam.click(sam.button("Ask for this shift"))
        sam.look(sam.page.get_by_text("Waiting for your manager", exact=True), seconds=0.3)
        sam.rest(0.8)
        maria.go("/requests")
        row = maria.look(maria.page.locator("li", has_text="Open shift"), "Sam Rivera", "37.25 hours", seconds=0.1)
        stage.show(maria)
        maria.rest(1.6)
        maria.click(row.get_by_role("button", name="Approve"))
        expect(maria.page.get_by_text("Request approved.")).to_be_visible()
        maria.rest(1.2)


def forecast(stage):
    maria = Screen(stage, WIDE)
    page = maria.page
    maria.sign_in("maria")
    maria.go("/forecast/upload")
    page.set_input_files("#file", BUILD / "pizzo-sales.csv")
    with stage.step("forecast", maria):
        maria.rest(0.6)
        maria.click(maria.button("Upload and preview"))
        page.wait_for_url(re.compile(r"/upload/\d+$"))
        maria.look("section[aria-labelledby=save-h]", "120", "new numbers")
        maria.rest(0.5)
        maria.click(maria.button("Save and train"))
        page.wait_for_url(lambda url: "/upload/" not in url)
        maria.go("/forecast?day=2026-11-22")
        maria.look("section[aria-labelledby=day-h]", "likely", "sales before tax")
        maria.rest(1.4)
        maria.click(page.locator(".views").get_by_role("link", name="Week"))
        page.wait_for_url("**/forecast/week")
        maria.look("section[aria-labelledby=week-h]", "Friday looks busiest")
        maria.rest(1.8)
    with stage.step("accuracy", maria):
        maria.look("section[aria-labelledby=tests-h]", "In hindsight", "3 periods of 28 days", seconds=1.6)
        row = page.get_by_role("row")
        for name, number in (("The app's pick at the time", "pick"), ("Weekday average", "weekday")):
            expect(row.filter(has_text=name).get_by_role("cell").nth(1)).to_have_text(stage.numbers[number])
            maria.point(row.filter(has_text=name))
            maria.rest(2.4)


@dataclass
class Scene:
    act: object
    steps: tuple


SCENES = {  # in the order of script.md, which ends with the closing card
    "pitch": Scene(pitch, ("bet", "waste", "tools", "asked")),
    "morning": Scene(morning, ("meet", "nine", "dough", "cheese")),
    "deal": Scene(deal, ("deal",)),
    "sick": Scene(sick, ("sick",)),
    "forecast": Scene(forecast, ("forecast", "accuracy")),
}


def warm_up(stage):
    """Open the pages before filming, so no model is trained on camera."""
    maria = Screen(stage, WIDE)
    maria.sign_in("maria")
    for path in ("/today", "/dough", "/forecast?day=2026-11-22", "/forecast/week"):
        maria.go(path)
    maria.browser.close()


def rehearse_upload(stage):
    """Upload the sales file once off camera. Saving it trains the models on the same numbers as the real take."""
    maria = Screen(stage, WIDE)
    maria.sign_in("maria")
    maria.go("/forecast/upload")
    maria.page.set_input_files("#file", BUILD / "pizzo-sales.csv")
    maria.button("Upload and preview").click()
    maria.button("Save and train").click()
    maria.page.get_by_text("Ready.").wait_for()
    maria.browser.close()


def film(name, shop, seconds, numbers):
    """Record one scene on its own copy of the shop."""
    folder = BUILD / name
    folder.mkdir()
    database = folder / "shop.db"
    shutil.copy(BUILD / "shop.db", database)
    if name == "forecast":
        forget_old_sales(database, shop)
    with web_app(database, folder / "server.log") as url, sample_site(url, folder / "site") as site, \
            sync_playwright() as play:
        stage = Stage(play, url, folder, seconds)
        stage.site, stage.numbers = site, numbers
        if name == "forecast":
            rehearse_upload(stage)
        warm_up(stage)
        if name == "forecast":
            forget_old_sales(database, shop)
        SCENES[name].act(stage)
    if [step.name for step in stage.steps] != list(SCENES[name].steps):
        raise RuntimeError(f"The steps of {name} don't match SCENES.")
    return stage.steps


# ---------- Pictures and video ----------

FONTS = ("https://fonts.googleapis.com/css2?family=Atkinson+Hyperlegible:wght@400;700"
         "&family=Bricolage+Grotesque:opsz,wght@12..96,800&display=swap")


def backdrop(screen, text):
    """The page behind the recording: the caption strip, a phone body, or the badges."""
    def logo(name):
        data = base64.b64encode((ROOT / "static" / "brand" / name).read_bytes()).decode()
        return f'<img src="data:image/svg+xml;base64,{data}" alt="">'
    inside = ""
    if screen.shape is None:
        both = screen.label == "both"
        inside = f'<div class="card">{logo("pizzo-logo.svg")}{logo("food-manager-engine-logo.svg") if both else ""}</div>'
        if both:
            inside += ('<div class="names"><span>Pizzo</span><span>Food Manager Engine</span></div>'
                       '<div class="note">Made-up shop and sample data. AI-generated voice.</div>')
    elif screen.shape is PHONE:
        (x, y), (w, h) = PHONE["at"], PHONE["size"]
        inside = (f'<div class="phone" style="left:{x - 16}px;top:{y - 22}px;width:{w + 32}px;height:{h + 44}px"></div>'
                  f'<div class="who">{escape(screen.label)}</div>')
    return f"""<!doctype html><link rel="stylesheet" href="{FONTS}"><style>
      body{{margin:0;width:{WIDTH}px;height:{HEIGHT}px;background:#E7F3EC;position:relative;overflow:hidden;
        font-family:'Atkinson Hyperlegible',sans-serif;color:#1F2A24}}
      .strip{{position:absolute;left:0;right:0;bottom:0;height:{STRIP}px;background:#1F2A24;color:#fff;font-size:36px;
        line-height:1.25;display:flex;align-items:center;justify-content:center;text-align:center;padding:0 250px;
        box-sizing:border-box;text-wrap:balance}}
      .strip small{{position:absolute;left:48px;font-size:26px;color:#C9D6CF;white-space:nowrap}}
      .phone{{position:absolute;background:#1F2A24;border-radius:38px}}
      .who{{position:absolute;left:0;width:680px;top:420px;text-align:right;font:800 54px 'Bricolage Grotesque'}}
      .card,.names{{position:absolute;left:0;right:0;display:flex;justify-content:center;gap:160px}}
      .card{{top:230px}} .card img{{width:380px;height:380px}}
      .note{{position:absolute;left:0;right:0;top:800px;text-align:center;font-size:32px;color:#5F6B64}}
      .names{{top:660px;font:800 54px 'Bricolage Grotesque'}} .names span{{width:380px;text-align:center;white-space:nowrap;
        display:flex;justify-content:center}}
    </style>{inside}<div class="strip"><small>{DEMO_NOTE}</small><span>{escape(text)}</span></div>"""


def draw_backdrops(steps, lines):
    with sync_playwright() as play:
        browser = play.chromium.launch()
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT})
        for step in steps:
            for number, (screen, _) in enumerate(step.parts()):
                page.set_content(backdrop(screen, lines[step.name]))
                page.evaluate("document.fonts.ready")
                fits = page.evaluate("""strip => {
                  const [note, line] = ['small', 'span'].map(tag => document.querySelector(`.strip ${tag}`).getBoundingClientRect());
                  return line.height <= strip && note.width > 0 && note.right + 20 <= line.left; }""", STRIP)
                if not fits:
                    raise SystemExit(f"The caption for {step.name} is too long.")
                page.screenshot(path=BUILD / f"{step.name}-{number}.png")
        browser.close()


COLOR = "out_color_matrix=bt709:out_range=tv"


def render(step):
    """One step as a clip: its backdrops, its recordings and its line, all the same length."""
    def frame(at):
        return round((at - step.begins) * FPS)

    parts, total = step.parts(), frame(step.ends)
    starts = [0, *(frame(pictures[0][0]) for _, pictures in parts[1:]), total]
    inputs, filters, count = ["-i", BUILD / f"{step.name}.wav"], [], 1
    for number, (screen, pictures) in enumerate(parts):
        length = starts[number + 1] - starts[number]
        inputs += ["-loop", "1", "-framerate", FPS, "-i", BUILD / f"{step.name}-{number}.png"]
        filters.append(f"[{count}:v]scale={COLOR},format=yuv420p,setsar=1[back{number}]")
        top, count = f"[back{number}]", count + 1
        if screen.shape:
            begins, ends = step.begins + starts[number] / FPS, step.begins + starts[number + 1] / FPS
            times = [min(max(at, begins), ends) for at, _ in pictures]
            listed = [f"file '{path}'\nduration {max(after - at, 0.001):.4f}"
                      for (_, path), at, after in zip(pictures, times, [*times[1:], ends])]
            (BUILD / f"{step.name}-{number}.txt").write_text("\n".join(listed) + "\n")
            inputs += ["-f", "concat", "-safe", "0", "-i", BUILD / f"{step.name}-{number}.txt"]
            (x, y), (w, h) = screen.shape["at"], screen.shape["size"]
            filters.append(f"[{count}:v]scale={w}:{h}:flags=lanczos:in_color_matrix=bt601:{COLOR},fps={FPS},"
                           f"format=yuv420p,setsar=1[app{number}];[back{number}][app{number}]overlay={x}:{y},"
                           f"format=yuv420p[over{number}]")
            top, count = f"[over{number}]", count + 1
        filters.append(f"{top}trim=end_frame={length},setpts=PTS-STARTPTS[part{number}]")
    joined = "".join(f"[part{number}]" for number in range(len(parts))) + f"concat=n={len(parts)}:v=1:a=0"
    if step.name in FADES:
        joined += "," + FADES[step.name].format(start=total / FPS - 0.8)
    clip = BUILD / f"{step.name}.mov"
    run("ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex",
        ";".join([*filters, f"{joined}[out]", f"[0:a]aresample=48000,adelay={int(LEAD * 1000)}:all=1,apad[voice]"]),
        "-map", "[out]", "-map", "[voice]", "-t", f"{total / FPS:.4f}", "-r", FPS, "-c:v", "libx264", "-preset", "fast",
        "-crf", "19", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-c:a", "pcm_s16le",
        "-ac", "2", clip)
    return clip


FADES = {"bet": "fade=t=in:st=0:d=0.6", "closing": "fade=t=out:st={start}:d=0.8"}


def loudness(*source):
    """How loud a sound is overall, in LUFS. Silence between lines doesn't count."""
    report = run("ffmpeg", "-hide_banner", "-nostats", *source, "-vn", "-af", "loudnorm=print_format=json", "-f", "null", "-")
    return float(json.loads(report[report.rindex("{"):report.rindex("}") + 1])["input_i"])


def seconds_of(path):
    return float(run("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path))


def stitch(clips, target):
    """Join the clips, with the music under them if there is any. Returns the length in seconds."""
    listing, joined = BUILD / "clips.txt", BUILD / "joined.mov"
    listing.write_text("".join(f"file '{clip}'\n" for clip in clips))
    run("ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", listing, "-c", "copy", joined)
    length = seconds_of(joined)
    inputs = ["-i", joined]
    sound = f"[0:a]volume={VOICE_LOUDNESS - loudness('-i', joined):.2f}dB[voice]"
    last = "[voice]"
    if MUSIC.exists():
        track = ["-stream_loop", "-1", "-t", f"{length:.3f}", "-i", MUSIC]  # repeats if it's too short
        inputs += track
        sound += (f";[1:a]aresample=48000,volume={MUSIC_LOUDNESS - loudness(*track):.2f}dB,afade=t=in:d=1,"
                  f"afade=t=out:st={length - 2.5:.3f}:d=2.5[music];[voice][music]amix=inputs=2:duration=first:normalize=0[both]")
        last = "[both]"
    print(f"Music: {MUSIC.name if MUSIC.exists() else 'none (add demo/music.mp3 to have some)'}")
    run("ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", f"{sound};{last}alimiter=limit=0.84:level=0[out]",
        "-map", "0:v", "-map", "[out]", "-c:v", "copy", "-ar", "48000", "-c:a", "aac", "-b:a", "160k",
        "-movflags", "+faststart", "-metadata", "title=Food Manager Engine demo",
        "-metadata", "comment=Sample data. The narration is an AI voice generated from demo/script.md.", target)
    return seconds_of(target)


def main():
    parser = argparse.ArgumentParser(description="Record the demo video.")
    parser.add_argument("--only", choices=SCENES, help="record one scene, to demo/build/")
    only = parser.parse_args().only
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        raise SystemExit("Install ffmpeg first: brew install ffmpeg")
    if sync_playwright is None:
        raise SystemExit("Install the recorder's packages first: pip install -r demo/requirements.txt")
    started = time.time()
    shutil.rmtree(BUILD, ignore_errors=True)
    BUILD.mkdir()

    shop, numbers = make_shop(BUILD / "shop.db")
    lines = read_script(numbers)
    seconds = record_voice(lines)
    chosen = [only] if only else list(SCENES)
    print(f"Recording {', '.join(chosen)}...")
    with ThreadPoolExecutor(len(chosen)) as pool:
        filmed = list(pool.map(lambda name: film(name, shop, seconds, numbers), chosen))
    steps = [step for scene in filmed for step in scene]
    if not only:
        steps.append(Step("closing", 0, LEAD + seconds["closing"] + PAUSE + 1, [(0, Card("both"), None)]))

    draw_backdrops(steps, lines)
    with ThreadPoolExecutor(3) as pool:
        clips = list(pool.map(render, steps))
    draft = BUILD / (f"{only}.mp4" if only else "all.mp4")
    length = stitch(clips, draft)
    for step in steps:
        print(f"  {step.name:9}{step.ends - step.begins:5.1f} s  voice {seconds[step.name]:4.1f} s  {len(step.frames):4} pictures")
    if length > MAX_SECONDS:
        raise SystemExit(f"The video is {length:.0f} seconds, over {MAX_SECONDS}. Shorten demo/script.md. Draft: {draft}")
    if not only:
        shutil.move(draft, VIDEO)
    print(f"{VIDEO if not only else draft}: {length:.1f} seconds. Built in {time.time() - started:.0f} seconds.")


if __name__ == "__main__":
    main()
