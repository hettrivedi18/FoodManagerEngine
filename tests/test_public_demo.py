"""The public demo: a private copy for each visitor, nothing harmful to reach, and off unless it's turned on."""
import io
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from flask import g
from sqlalchemy import update

from conftest import MANAGER, PASSWORD
from fme import forecast
from fme.db import admin_session, make_engine
from fme.mail import send_mail
from fme.models import RestaurantSettings, User
from fme.seed import seed
from fme.web import create_app, demo
from scripts import build_demo

ROOT = Path(__file__).resolve().parent.parent
HTTPS = "https://localhost"
LIVE_PAGES = ["/today", "/forecast", "/forecast/week", "/dough", "/schedule", "/orders", "/staff", "/deals"]


@pytest.fixture(scope="session")
def built(tmp_path_factory):
    """The files Render's build makes, once for all tests."""
    folder = tmp_path_factory.mktemp("built")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("fme.web.ENV_FILE", folder / "no.env")
        patch.setattr(forecast, "saved", {})
        patch.setattr(forecast, "fit", forecast.fit)
        for name, value in {"PUBLIC_DEMO": "true", "PUBLIC_DEMO_DIR": str(folder), "SECRET_KEY": "b" * 40,
                            "BASE_URL": HTTPS}.items():
            patch.setenv(name, value)
        build_demo.build(folder)
    return folder


@pytest.fixture
def demo_on(built, tmp_path, monkeypatch):
    """The settings for the public demo, on a fresh copy of the built files. Returns their folder."""
    folder = tmp_path / "public-demo"
    shutil.copytree(built, folder)
    monkeypatch.setattr(forecast, "saved", {})
    monkeypatch.setattr(forecast, "fit", forecast.fit)
    monkeypatch.setenv("PUBLIC_DEMO", "true")
    monkeypatch.setenv("PUBLIC_DEMO_DIR", str(folder))
    return folder


@pytest.fixture
def demo_app(demo_on):
    app = create_app()  # with CSRF checks on, as visitors get it
    yield app
    app.extensions["engine"].dispose()


class Visitor:
    """A browser on https, which sends each page's CSRF token back like a real form."""

    def __init__(self, app, address="203.0.113.1"):
        self.client = app.test_client()
        self.options = {"base_url": HTTPS, "environ_base": {"REMOTE_ADDR": address}}

    def get(self, path, **options):
        return self.client.get(path, **self.options, **options)

    def post(self, path, data=None, token_from="/orders", **options):
        found = re.search(r'name="csrf_token" value="([^"]+)"', self.get(token_from).text)
        return self.client.post(path, data={"csrf_token": found and found.group(1), **(data or {})},
                                headers={"Referer": HTTPS + token_from}, **self.options, **options)

    def start(self):
        return self.client.post("/demo", **self.options)

    @property
    def token(self):
        with self.client.session_transaction(base_url=HTTPS) as session:
            return session.get("demo_copy")


@pytest.fixture
def visit(demo_app):
    """visit() returns a new visitor who has started the demo."""
    def visit(address="203.0.113.1"):
        visitor = Visitor(demo_app, address)
        assert visitor.start().location == "/"
        return visitor
    return visit


def copies(app):
    return app.extensions["demo_copies"]


# ---------- Off by default ----------

@pytest.mark.parametrize("value", [None, "", "false", "1", "yes"])
def test_the_demo_is_off_unless_the_setting_is_true(engine, pizzo, monkeypatch, value):
    monkeypatch.delenv("PUBLIC_DEMO", raising=False)
    if value is not None:
        monkeypatch.setenv("PUBLIC_DEMO", value)
    app = create_app()
    client = app.test_client()
    page = client.get("/login").text
    assert "Try the demo" not in page and 'name="password"' in page
    assert client.post("/demo").status_code == 404
    assert client.get("/forgot-password").status_code == 200
    assert "demo_copies" not in app.extensions and app.config["MAX_SALES_KB"] == 2048
    app.extensions["engine"].dispose()


# ---------- Refusing to start ----------

def change_clean(folder, statement):
    engine = make_engine(f"sqlite:///{folder / 'clean.db'}")
    with admin_session(engine) as session:
        session.execute(statement)
        session.commit()
    engine.dispose()


def test_it_refuses_a_shop_that_isnt_a_demo(demo_on):
    change_clean(demo_on, update(RestaurantSettings).values(demo_now=None))
    with pytest.raises(RuntimeError, match="only runs on demo shops"):
        create_app()


def test_it_refuses_a_database_with_passwords(demo_on):
    change_clean(demo_on, update(User).where(User.email == MANAGER).values(password_hash="x"))
    with pytest.raises(RuntimeError, match="without passwords"):
        create_app()


def test_it_refuses_to_hide_the_banner(demo_on, monkeypatch):
    monkeypatch.setenv("HIDE_DEMO_BANNER", "true")
    with pytest.raises(RuntimeError, match="must see the demo banner"):
        create_app()


def test_it_refuses_debug_mode(demo_on, monkeypatch):
    monkeypatch.setenv("FLASK_DEBUG", "1")
    with pytest.raises(RuntimeError, match="debug"):
        create_app()


def test_it_says_what_to_run_when_it_isnt_built(demo_on):
    (demo_on / "clean.db").unlink()
    with pytest.raises(RuntimeError, match="scripts.build_demo"):
        create_app()


def test_it_never_opens_the_normal_database(tmp_path, engine, visit):
    seed(engine, demo=True)
    before = (tmp_path / "test.db").read_bytes()
    visitor = visit()
    assert visitor.post("/orders/suppliers", {"name": "Demo only"}).status_code == 302
    assert (tmp_path / "test.db").read_bytes() == before


# ---------- The button ----------

def test_the_button_signs_in_without_showing_a_password(demo_app):
    visitor = Visitor(demo_app)
    page = visitor.get("/login").text
    assert "Try the demo" in page and "password" not in page.lower()
    assert visitor.start().location == "/"
    assert "Good morning, Maria" in visitor.get("/today").text
    assert visitor.start().location == "/" and len(copies(demo_app)) == 1  # pressing it again keeps the same copy


def test_wrong_passwords_never_lock_the_button(demo_app):
    visitor = Visitor(demo_app)
    for _ in range(50):
        reply = visitor.client.post("/login", data={"email": MANAGER, "password": "wrong"}, **visitor.options)
        assert (reply.status_code, reply.location) == (302, "/login")
    assert "The demo has no passwords" in visitor.get("/login").text
    assert visitor.start().location == "/"
    assert visitor.get("/today").status_code == 200


def test_starting_has_its_own_limit_for_each_address(demo_app):
    for _ in range(10):
        assert Visitor(demo_app).start().status_code == 302
    assert Visitor(demo_app).start().status_code == 429
    assert Visitor(demo_app, "203.0.113.2").start().status_code == 302


# ---------- What's blocked ----------

def test_every_form_is_listed_as_allowed_or_blocked(demo_app):
    assert not demo.ALLOWED & demo.BLOCKED
    forms = {rule.endpoint for rule in demo_app.url_map.iter_rules() if "POST" in rule.methods}
    assert forms == (demo.ALLOWED | demo.BLOCKED | {"auth.login"})
    assert demo.is_blocked("pages.something_new", "POST")


BLOCKED_FORMS = ["/forgot-password", "/invite/abc", "/reset/abc", "/staff/invite", "/staff/2/link",
                 "/staff/2/deactivate", "/staff/2/reactivate", "/staff/2/documents"]


@pytest.mark.parametrize("path", BLOCKED_FORMS)
def test_blocked_forms_are_refused(demo_app, visit, path):
    visitor = visit()
    reply = visitor.post(path, {"email": MANAGER, "name": "New", "password": PASSWORD, "confirm": PASSWORD})
    assert reply.status_code == 403 and "turned off in the public demo" in reply.text
    # The same without signing in first.
    assert Visitor(demo_app).client.post(path, base_url=HTTPS).status_code == 403


@pytest.mark.parametrize("path", ["/forgot-password", "/invite/abc", "/reset/abc"])
def test_password_pages_dont_open(demo_app, path):
    assert Visitor(demo_app).get(path).status_code == 403


def test_blocked_buttons_arent_shown(visit):
    visitor = visit()
    staff, person = visitor.get("/staff").text, visitor.get("/staff/2").text
    assert "Create invite link" not in staff and "reset link" not in staff
    assert "Deactivate" not in person and "Share document" not in person


def test_nobody_can_change_a_role(demo_app, visit):
    visitor = visit()
    assert visitor.post("/staff/2", {"job": "oven", "wage": "18.00", "role": "manager"}).status_code == 302
    rows = sqlite3.connect(copies(demo_app).find(visitor.token)).execute("select id from users where role = 'manager'")
    assert len(rows.fetchall()) == 1


def test_email_is_off(demo_app, visit, monkeypatch, capsys):
    monkeypatch.setattr("smtplib.SMTP", lambda *_, **__: pytest.fail("It tried to send an email"))
    assert demo_app.config["MAIL_BACKEND"] == "off"
    send_mail(None, demo_app.config, "a@b.example", "Hello", "Secret link")  # no session: it can't save either
    assert "Secret link" not in capsys.readouterr().out
    visitor = visit()
    visitor.post("/forgot-password", {"email": MANAGER})
    rows = sqlite3.connect(copies(demo_app).find(visitor.token)).execute("select count(*) from outbox").fetchone()
    assert rows == (0,)


def test_email_stays_off_when_smtp_is_set(demo_on, monkeypatch):
    for name, value in {"MAIL_BACKEND": "smtp", "SMTP_HOST": "mail.example", "SMTP_FROM": "a@b.example"}.items():
        monkeypatch.setenv(name, value)
    assert create_app().config["MAIL_BACKEND"] == "off"


def test_no_page_shows_the_outbox(demo_app, visit):
    assert not [rule.rule for rule in demo_app.url_map.iter_rules() if "outbox" in rule.rule or "mail" in rule.rule]
    assert visit().get("/outbox").status_code == 404


# ---------- Uploads ----------

def upload(visitor, content):
    return visitor.post("/forecast/upload", {"file": (io.BytesIO(content), "sales.csv")},
                        content_type="multipart/form-data")


def test_uploads_are_small(visit):
    visitor = visit()
    assert "up to 250 KB" in visitor.get("/forecast/upload").text
    a_bit_big = upload(visitor, b"x" * (251 * 1024))
    assert a_bit_big.status_code == 400 and "must be 250 KB or smaller" in a_bit_big.text
    assert upload(visitor, b"x" * (900 * 1024)).status_code == 413


def test_uploads_work_and_are_limited_for_each_visitor(visit):
    good = b"date,item,size,quantity\n2026-11-19,Cheese,Large,140\n"
    visitor = visit()
    for _ in range(6):
        assert upload(visitor, good).status_code == 302
    assert upload(visitor, good).status_code == 429
    assert upload(visit(), good).status_code == 302


# ---------- A copy for each visitor ----------

def test_visitors_never_see_each_others_changes(visit):
    first, second = visit(), visit("203.0.113.2")
    assert first.post("/orders/suppliers", {"name": "Rude Words Inc"}).status_code == 302
    assert "Rude Words Inc" in first.get("/orders").text
    assert "Rude Words Inc" not in second.get("/orders").text
    assert "Rude Words Inc" not in visit("203.0.113.3").get("/orders").text


def test_logging_out_deletes_the_copy(demo_app, visit):
    visitor = visit()
    path = copies(demo_app).find(visitor.token)
    assert path.exists()
    assert visitor.post("/logout").location == "/login"
    assert not path.exists() and len(copies(demo_app)) == 0


def test_a_copy_unused_for_an_hour_is_deleted(demo_app, visit, clock):
    visitor = visit()
    path = copies(demo_app).find(visitor.token)
    clock(59 * 60)
    assert visitor.get("/today").status_code == 200  # which counts as using it
    clock(59 * 60)
    assert visitor.get("/today").status_code == 200
    clock(61 * 60)
    visit("203.0.113.2")
    assert not path.exists() and len(copies(demo_app)) == 1


def ends_kindly(visitor, reply):
    assert (reply.status_code, reply.location) == (302, "/login")
    page = visitor.get("/login")
    assert page.status_code == 200
    assert "Your demo has ended" in page.text and "Try the demo" in page.text
    assert "Your demo has ended" not in visitor.get("/login").text  # said once
    assert visitor.start().location == "/" and visitor.get("/today").status_code == 200


def test_an_expired_visitor_goes_back_to_the_button(visit, clock):
    visitor = visit()
    clock(61 * 60)
    ends_kindly(visitor, visitor.get("/orders"))


def test_an_expired_visitor_can_press_a_button_on_an_old_page(demo_app, visit, clock):
    visitor = visit()
    old_page = re.search(r'name="csrf_token" value="([^"]+)"', visitor.get("/orders").text).group(1)
    clock(61 * 60)
    ends_kindly(visitor, visitor.client.post("/orders/suppliers", data={"csrf_token": old_page, "name": "Late"},
                                             **visitor.options))
    # The cookie itself is gone, for example after the browser was closed.
    visitor = Visitor(demo_app, "203.0.113.2")
    ends_kindly(visitor, visitor.client.post("/orders/suppliers", data={"name": "Late"}, **visitor.options))


def test_an_expired_visitor_can_press_try_the_demo_at_once(visit, clock):
    visitor = visit()
    clock(61 * 60)
    assert visitor.start().location == "/"
    assert visitor.get("/today").status_code == 200


def test_a_demo_ends_after_a_working_day_even_in_use(visit, clock):
    visitor = visit()
    for _ in range(9):
        clock(55 * 60)
        reply = visitor.get("/today")
    ends_kindly(visitor, reply)


def test_a_restart_returns_to_clean_data(demo_app, visit):
    visitor = visit()
    clean = copies(demo_app).clean
    before = clean.read_bytes()
    visitor.post("/orders/suppliers", {"name": "Before the restart"})
    old_token = visitor.token
    again = create_app()  # the same SECRET_KEY, so the cookie is still valid
    assert not list(copies(again).folder.iterdir()) and clean.read_bytes() == before
    returning = Visitor(again)
    with returning.client.session_transaction(base_url=HTTPS) as session:
        session["demo_copy"] = old_token
    ends_kindly(returning, returning.get("/today"))
    assert "Before the restart" not in returning.get("/orders").text


def test_a_visitor_cant_fill_the_disk(demo_app, visit):
    path = copies(demo_app).find(visit().token)
    with demo_app.app_context():
        g.visitor_database = path
        with demo_app.extensions["engine"].connect() as connection:
            assert connection.exec_driver_sql("PRAGMA max_page_count").scalar() == demo.MAX_PAGES


# ---------- When it's full ----------

@pytest.fixture
def full(demo_app, visit, monkeypatch):
    """A demo with room for 3, where the first visitor has been idle the longest."""
    monkeypatch.setattr(demo, "MAX_COPIES", 3)
    return [visit(f"203.0.113.{number}") for number in range(1, 4)]


def test_the_limit_is_forty():
    assert (demo.MAX_COPIES, demo.SPARE_IDLE, demo.KEEP_IDLE) == (40, 600, 3600)


def test_a_full_demo_says_its_busy(demo_app, full, clock):
    clock(9 * 60)
    reply = Visitor(demo_app, "203.0.113.9").start()
    assert reply.status_code == 503 and reply.headers["Retry-After"] == "600"
    assert "The demo is busy" in reply.text and "Try again" in reply.text and "Demo mode" in reply.text
    assert all(visitor.get("/today").status_code == 200 for visitor in full)


def test_a_full_demo_replaces_the_longest_idle(demo_app, full, visit, clock):
    clock(6 * 60)
    assert full[0].get("/today").status_code == full[2].get("/today").status_code == 200
    clock(5 * 60)  # the second visitor has now been idle for 11 minutes, the others for 5
    visit("203.0.113.9")
    assert len(copies(demo_app)) == 3
    assert full[0].get("/today").status_code == full[2].get("/today").status_code == 200
    ended = full[1].get("/today")
    assert ended.location == "/login" and "Your demo has ended" in full[1].get("/login").text
    assert Visitor(demo_app, "203.0.113.10").start().status_code == 503  # nobody else is idle long enough


# ---------- Behind a proxy ----------

def test_the_visitors_address_and_https_come_from_the_proxy(demo_on, monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXIES", "2")
    app = create_app()

    def start(client_sends, visitor="198.51.100.7"):
        # Each proxy adds the address it was called from, after whatever the client made up.
        chain = ", ".join(filter(None, [client_sends, visitor, "172.64.0.1"]))
        return app.test_client().post("/demo", headers={"X-Forwarded-For": chain, "X-Forwarded-Proto": "https"})

    replies = [start(f"10.0.0.{number}") for number in range(11)]
    assert [reply.status_code for reply in replies] == [302] * 10 + [429]  # a made-up address doesn't help
    assert start(None, "198.51.100.8").status_code == 302  # and other visitors aren't affected
    assert replies[0].headers["Strict-Transport-Security"] and "Secure;" in replies[0].headers["Set-Cookie"]


def test_proxy_headers_are_ignored_by_default(app, client):
    for _ in range(5):
        client.post("/login", data={"email": MANAGER, "password": "x"}, headers={"X-Forwarded-For": "10.0.0.1"})
    reply = client.post("/login", data={"email": "new@x.example", "password": "x"},
                        headers={"X-Forwarded-For": "10.0.0.2", "X-Forwarded-Proto": "https"})
    assert reply.status_code == 429 and "Strict-Transport-Security" not in reply.headers


# ---------- The banner and the build ----------

def test_every_page_says_its_a_demo_that_resets(demo_app, visit):
    visitor = visit()
    pages = [Visitor(demo_app).get("/login"), visitor.get("/staff/invite"), visitor.get("/nothing-here")] + [
        visitor.get(path) for path in LIVE_PAGES + ["/more", "/events", "/inventory", "/recipes", "/bills", "/goals"]]
    for page in pages:
        assert "Demo mode: today is Fri, Nov 20, 2026." in page.text and "Changes are erased" in page.text


def test_the_main_pages_use_the_saved_forecasts(demo_app, visit, monkeypatch):
    forecast.predict_once.cache_clear()
    monkeypatch.setattr(forecast, "fit", lambda *_: pytest.fail("It trained a model"))
    visitor = visit()
    for path in LIVE_PAGES:
        assert visitor.get(path).status_code == 200, path


def test_saved_forecasts_match_new_ones(demo_app):
    asked = list(forecast.saved)[::25]
    assert len(asked) >= 8
    for method, rows, quantities, row in asked:
        fresh = forecast.predict(forecast.fit(method, rows, quantities), method, row)
        assert forecast.saved[method, rows, quantities, row] == fresh


def test_the_build_holds_only_the_made_up_shop(built):
    clean = sqlite3.connect(built / "clean.db")
    assert clean.execute("select slug from restaurants").fetchall() == [("pizzo",)]
    emails = [email for email, in clean.execute("select email from users")]
    assert emails and all(email.endswith("@pizzo.example") for email in emails)
    assert clean.execute("select count(*) from users where password_hash is not null").fetchone() == (0,)
    assert clean.execute("select count(*) from outbox").fetchone() == (0,)


def test_scikit_learn_loads_only_when_a_model_is_trained():
    code = "import sys, fme.web, fme.web.pages, fme.forecast; print('sklearn' in sys.modules)"
    assert subprocess.check_output([sys.executable, "-c", code], cwd=ROOT, text=True).strip() == "False"


def test_render_runs_one_safe_process():
    text = (ROOT / "render.yaml").read_text()
    assert "--workers 1 " in text and "0.0.0.0:$PORT" in text and "--threads 2" in text
    assert "server.py" not in text and "debug" not in text.lower() and "plan: free" in text
    assert re.search(r"key: SECRET_KEY\s+generateValue: true", text)
    assert re.search(r'key: COOKIE_SECURE\s+value: "true"', text)
    assert "fastmcp" not in (ROOT / "requirements-web.txt").read_text()
