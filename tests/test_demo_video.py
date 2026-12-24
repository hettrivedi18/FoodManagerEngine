"""The demo video's rules: the banner hides only while recording, and "Demo data" shows instead."""
import logging
import re

import pytest

from conftest import MANAGER, PASSWORD, try_login
from demo import record
from fme.db import shop_session
from fme.forecast import latest_tests
from fme.seed import seed
from fme.security import set_password
from fme.models import User
from fme.web import create_app
from sqlalchemy import select

BANNER = "Demo mode: today is"


@pytest.fixture
def demo_shop(engine):
    """Pizzo in demo mode, where Maria has PASSWORD."""
    shop = seed(engine, demo=True)
    with shop_session(engine, shop) as session:
        set_password(session, session.scalar(select(User).where(User.email == MANAGER)), PASSWORD)
        session.commit()
    return shop


def today_page(address="/today"):
    app = create_app()
    app.config["WTF_CSRF_ENABLED"] = False
    client = app.test_client()
    assert try_login(client, MANAGER).status_code == 302
    page = client.get(address).text
    app.extensions["engine"].dispose()
    assert "Morning Brief" in page
    return page


@pytest.mark.parametrize("value", [None, "", "false", "0", "1", "yes"])
def test_the_banner_shows_unless_the_setting_is_true(demo_shop, monkeypatch, caplog, value):
    monkeypatch.delenv("HIDE_DEMO_BANNER", raising=False)
    if value is not None:
        monkeypatch.setenv("HIDE_DEMO_BANNER", value)
    assert BANNER in today_page()
    assert "HIDE_DEMO_BANNER" not in caplog.text


def test_the_setting_hides_the_banner_and_warns_at_startup(demo_shop, monkeypatch, caplog):
    monkeypatch.setenv("HIDE_DEMO_BANNER", "true")
    with caplog.at_level(logging.WARNING):
        create_app().extensions["engine"].dispose()
    [warning] = [entry for entry in caplog.records if "HIDE_DEMO_BANNER" in entry.message]
    assert warning.levelno == logging.WARNING and "for recording the demo video only" in warning.message
    assert BANNER not in today_page()


def test_visitors_and_the_env_file_cannot_hide_it(demo_shop, monkeypatch, tmp_path):
    monkeypatch.delenv("HIDE_DEMO_BANNER", raising=False)
    (tmp_path / "no.env").write_text("HIDE_DEMO_BANNER=true\n")  # where the tests' app looks for .env
    assert BANNER in today_page("/today?HIDE_DEMO_BANNER=true&hide_demo_banner=true")


def test_the_recorder_hides_the_banner_and_every_picture_says_demo_data():
    assert record.app_settings("shop.db", "http://127.0.0.1")["HIDE_DEMO_BANNER"] == "true"
    pictures = [record.Card("pizzo"), record.Card("both")]
    for shape, label in ((record.WIDE, ""), (record.PHONE, "Dee's phone")):
        screen = object.__new__(record.Screen)
        screen.shape, screen.label = shape, label
        pictures.append(screen)
    for picture in pictures:
        strip = re.search(r'<div class="strip">(.*?)</div>', record.backdrop(picture, "A line")).group(1)
        assert strip == "<small>Demo data</small><span>A line</span>"
    for shape in (record.WIDE, record.PHONE):  # the app always ends above the strip
        assert shape["at"][1] + shape["size"][1] <= record.HEIGHT - record.STRIP


def test_the_script_quotes_the_apps_own_numbers(engine, demo_shop):
    with shop_session(engine, demo_shop) as session:
        numbers = record.accuracy_numbers(session)
        [used] = [test for test in latest_tests(session) if test.used]
        assert used.pick_size_mae > used.size_mae  # the pick, not the best method in hindsight
    page = today_page_of_scores()
    pick, weekday = (re.search(rf'<th scope="row">{name}</th><td>[\d.]+</td><td>([\d.]+)</td>', page).group(1)
                     for name in ("The app's pick at the time", "Weekday average"))
    assert numbers == {"pick": pick, "weekday": weekday}
    line = record.read_script(numbers)["accuracy"]
    assert pick in line and weekday in line and "synthetic data" in line and "{" not in line
    assert not re.search(r"\d", (record.HERE / "script.md").read_text().split("\n12. ")[1].split("\n")[0])


def today_page_of_scores():
    app = create_app()
    app.config["WTF_CSRF_ENABLED"] = False
    client = app.test_client()
    try_login(client, MANAGER)
    page = client.get("/forecast/week").text
    app.extensions["engine"].dispose()
    return page


def test_the_voice_says_whole_numbers_plainly():
    assert record.spoken("by 3.55, or 4.00.") == "by 3.55, or 4."
