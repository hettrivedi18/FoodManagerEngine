"""Start the built public demo like Render does, send visitors through it and measure its memory.

    python -m scripts.build_demo && python -m scripts.check_demo

Fails if a page breaks or memory goes over LIMIT_MB. GitHub Actions runs it, which gives the use on Linux.
"""
import http.cookiejar
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta

LIMIT_MB = 450  # Render's free plan has 512
VISITORS = 40   # all the copies the demo allows
PAGES = ("/today", "/forecast", "/forecast/week", "/dough", "/schedule", "/staff", "/orders")


def memory(pid):
    """MB used by gunicorn and its worker."""
    rows = [line.split() for line in subprocess.check_output(["ps", "-Ao", "pid=,ppid=,rss="], text=True).splitlines()]
    return sum(int(rss) for child, parent, rss in rows if str(pid) in (child, parent)) / 1024


class Visitor:
    def __init__(self, url, number):
        self.url = url
        self.number = number
        self.browser = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.browser.addheaders = [("X-Forwarded-For", f"203.0.113.{number}")]  # each from its own address

    def get(self, path):
        with self.browser.open(self.url + path, timeout=60) as reply:
            return reply.read().decode()

    def post(self, path, data, **headers):
        try:
            with self.browser.open(urllib.request.Request(self.url + path, data, headers), timeout=60) as reply:
                return reply.url, reply.read().decode()
        except urllib.error.HTTPError as error:
            raise SystemExit(f"{path} answered {error.code}: {re.findall(r'<p.*?</p>', error.read().decode())}")

    def upload_sales(self):
        """120 days of sales that no other visitor has, so the models train again."""
        token = re.search(r'name="csrf_token" value="([^"]+)"', self.get("/forecast/upload")).group(1)
        rows = ["date,item,size,quantity"] + [
            f"{date(2026, 11, 19) - timedelta(days=back)},{pie},{size},{100 + (back * 7 + self.number * 3) % 40}"
            for back in range(120) for pie in ("Cheese", "Pepperoni") for size in ("Large", "Medium")]
        body = (f'--x\r\nContent-Disposition: form-data; name="csrf_token"\r\n\r\n{token}\r\n'
                '--x\r\nContent-Disposition: form-data; name="file"; filename="a.csv"\r\n\r\n'
                + "\n".join(rows) + "\r\n--x--\r\n")
        url, page = self.post("/forecast/upload", body.encode(), **{"Content-Type": "multipart/form-data; boundary=x"})
        found = re.findall(r'name="(match_\d+)".*?value="(\d+)" selected', page, re.S)
        _, page = self.post(urllib.parse.urlparse(url).path,
                            urllib.parse.urlencode([("csrf_token", token), *found]).encode())
        assert "Trained on" in page, "The upload wasn't saved"


def main():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url, log = f"http://127.0.0.1:{port}", tempfile.TemporaryFile("w+")
    env = {**os.environ, "PUBLIC_DEMO": "true", "SECRET_KEY": os.urandom(32).hex(), "BASE_URL": url,
           "COOKIE_SECURE": "false", "TRUSTED_PROXIES": "1", "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1",
           "MALLOC_ARENA_MAX": "2"}
    began = time.time()
    server = subprocess.Popen([sys.executable, "-m", "gunicorn", "fme.web:create_app()", "--bind", f"127.0.0.1:{port}",
                               "--workers", "1", "--threads", "2", "--timeout", "120", "--no-control-socket"], env=env, stdout=log, stderr=log)
    try:
        while True:
            try:
                Visitor(url, 0).get("/login")
                break
            except OSError:
                if server.poll() is not None or time.time() - began > 60:
                    raise SystemExit("The server didn't start.")
                time.sleep(0.1)
        print(f"Started in {time.time() - began:.1f} s: {memory(server.pid):.0f} MB")
        visitors = [Visitor(url, number) for number in range(1, VISITORS + 1)]
        for visitor in visitors:
            visitor.post("/demo", b"")
            for page in PAGES:
                assert "Demo mode" in visitor.get(page), page
        print(f"{VISITORS} visitors on {len(PAGES)} pages each: {memory(server.pid):.0f} MB")
        peak = 0
        for visitor in visitors:
            visitor.upload_sales()
            visitor.get("/forecast")
            peak = max(peak, memory(server.pid))
        print(f"All of them upload sales and train the models: {peak:.0f} MB at most ({time.time() - began:.0f} s in all)")
        if peak > LIMIT_MB:
            raise SystemExit(f"That's over the {LIMIT_MB} MB limit.")
    except BaseException:
        log.seek(0)
        print(log.read()[-3000:])
        raise
    finally:
        server.terminate()
        server.wait(20)


if __name__ == "__main__":
    main()
