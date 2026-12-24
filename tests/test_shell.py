"""The login page, the Today board and the navigation around every page."""
import re

import pytest

from conftest import MANAGER, STAFF, try_login
from fme.web.nav import SECTIONS

MANAGER_PATHS = {section.path for section in SECTIONS if section.role == "manager"}
STAFF_PATHS = {section.path for section in SECTIONS if section.role == "staff"}


def links(page):
    return set(re.findall(r'<a [^>]*href="(/[^"]*)"', page))


def test_login_page_renders(app, client):
    app.config["WTF_CSRF_ENABLED"] = True
    page = client.get("/login").text
    assert re.search(r'name="csrf_token" value="[^"]+"', page)
    assert 'id="sous"' in page and "js/login.js" in page
    assert "/forgot-password" in links(page)
    assert "brand/pizzo-logo.svg" in page and "brand/food-manager-engine-logo.svg" in page


def test_wrong_password_shows_the_error_and_keeps_the_email(client):
    page = try_login(client, MANAGER, "wrong password").text
    assert re.search(r'id="error" role="alert">Wrong email or password\.', page)
    assert f'value="{MANAGER}"' in page and "wrong password" not in page


def test_today_needs_a_login(client):
    reply = client.get("/today")
    assert (reply.status_code, reply.location) == (302, "/login")


def test_today_shows_the_board_marked_as_sample_data(log_in):
    page = log_in(MANAGER).get("/today").text
    for text in ("Good morning, Maria", "Sample data", "Morning Brief", "Yesterday vs. goals", "Tonight&#39;s dough",
                 "28 lb short", "Cheese check", "+18 lb", "Working now", "Deal live"):
        assert text in page or text.replace("&#39;", "'") in page, text
    assert "Last <span class=\"wide-only\">6</span>" in page


@pytest.mark.parametrize("email, home, mine, others", [
    (MANAGER, "/today", MANAGER_PATHS, STAFF_PATHS),
    (STAFF, "/my-shifts", STAFF_PATHS, MANAGER_PATHS),
])
def test_people_only_see_and_open_their_own_sections(log_in, email, home, mine, others):
    browser = log_in(email)
    for path in (home, "/more", "/no-such-page"):
        shown = links(browser.get(path).text)
        assert mine <= shown and not others & shown, path
    for path in mine:
        page = browser.get(path)
        assert page.status_code == 200 and 'aria-current="page"' in page.text, path
    for path in others:
        assert browser.get(path).status_code == 403, path


def test_schedule_placeholder(log_in):
    assert "<h1>Weekly schedule</h1>" in log_in(MANAGER).get("/schedule").text


def test_every_page_can_log_out(log_in):
    for email in (MANAGER, STAFF):
        assert 'action="/logout"' in log_in(email).get("/more").text


def test_static_files_load_without_a_login(client):
    page = client.get("/login").text
    files = set(re.findall(r'"(/static/[^"]+)"', page)) | {"/static/css/today.css", "/static/js/today.js"}
    assert len(files) >= 7
    for path in files:
        reply = client.get(path)
        assert reply.status_code == 200 and "no-store" not in reply.headers["Cache-Control"], path
    assert "no-store" in client.get("/static/nope.css").headers["Cache-Control"]
    assert "no-store" in client.get("/login").headers["Cache-Control"]
