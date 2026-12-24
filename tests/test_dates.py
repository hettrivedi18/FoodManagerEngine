"""Every page uses the shop's own "today": the fixed date in demo mode, the real date otherwise."""
import re
from datetime import datetime
from io import BytesIO
from pathlib import Path

import pytest

from conftest import MANAGER, PASSWORD, STAFF, user
from fme.db import shop_session
from fme.models import User
from fme.security import set_password
from fme.seed import seed
from fme.web.nav import SECTIONS

BANNER = "Demo mode: today is Fri, Nov 20, 2026"
RANGE = "You can forecast up to 14 days ahead: Fri, Nov 20 – Fri, Dec 4."


@pytest.fixture
def march(monkeypatch):
    """The real clock says March 3, 2027, far from the demo's date."""
    monkeypatch.setattr("fme.shop.utcnow", lambda: datetime(2027, 3, 3, 17, 0))


@pytest.fixture
def demo(app, engine, march, log_in):
    """log_in() for Pizzo in demo mode."""
    shop = seed(engine, reset=True, demo=True)
    with shop_session(engine, shop) as session:
        for email in (MANAGER, STAFF):
            set_password(session, session.get(User, user(engine, email).id), PASSWORD)
        session.commit()
    return log_in


def picker(page, name="day"):
    return re.search(rf'<input id="{name}"[^>]*>', page).group()


@pytest.mark.parametrize("day, shown", [
    ("2026-11-20", "Friday, Nov 20"), ("2026-12-02", "Wednesday, Dec 2"), ("2026-12-04", "Friday, Dec 4")])
def test_demo_mode_forecasts_14_days_from_the_demo_date(demo, day, shown):
    reply = demo(MANAGER).get(f"/forecast?day={day}")
    assert reply.status_code == 200 and shown in reply.text and 'class="message error"' not in reply.text
    assert 'min="2026-11-20" max="2026-12-04"' in picker(reply.text)


@pytest.mark.parametrize("day", ["2026-11-19", "2026-12-05", "2027-03-04", "12/02/2026", "soon"])
def test_a_day_out_of_range_is_told_the_range(demo, day):
    reply = demo(MANAGER).get("/forecast", query_string={"day": day})
    error = re.search(r'class="message error"[^>]*>([^<]*)', reply.text).group(1)
    assert reply.status_code == 400 and error == RANGE


def test_no_page_shows_the_real_date_in_demo_mode(demo):
    for email, role in ((MANAGER, "manager"), (STAFF, "staff")):
        browser = demo(email)
        for section in SECTIONS:
            if section.role == role:
                page = browser.get(section.path, follow_redirects=True).text
                assert BANNER in page, section.path
                assert not re.search(r"2027-03|Mar 3\b", page), section.path


def test_the_upload_page_shows_dates_that_work(demo):
    browser = demo(MANAGER)
    page = browser.get("/forecast/upload").text
    example = re.search(r"<pre[^>]*>(.*?)</pre>", page, re.S).group(1)
    assert "2026-11-19" in example
    preview = browser.post("/forecast/upload", data={"file": (BytesIO(example.encode()), "a.csv")}, follow_redirects=True).text
    assert "Save and train" in preview and "to fix" not in preview
    late = example.replace("2026-11-19", "2026-12-02")
    preview = browser.post("/forecast/upload", data={"file": (BytesIO(late.encode()), "a.csv")}, follow_redirects=True).text
    assert "Sales can go up to yesterday, Thu, Nov 19, 2026." in preview


def test_a_real_shop_uses_the_real_date(app, march, log_in):
    page = log_in(MANAGER).get("/forecast").text
    assert "Demo mode" not in page and 'min="2027-03-03" max="2027-03-17"' in picker(page)


def test_time_off_starts_today_at_the_earliest(demo):
    assert 'min="2026-11-20"' in picker(demo(STAFF).get("/my-requests").text, "first")


def test_only_the_shops_clock_reads_the_time():
    """Anything else would show the real date in demo mode."""
    allowed = {
        "models.py": 1, "shop.py": 1,                 # utcnow() itself, and the shop's clock
        "security.py": 5, "notifications.py": 1,      # when links expire and messages were read
        "sales_import.py": 1, "seed.py": 1,           # when a file was saved, and the demo data's last day
    }
    code = Path(__file__).parent.parent / "fme"
    found = {str(path.relative_to(code)): count for path in code.rglob("*.py")
             if (count := len(re.findall(r"date\.today\(|datetime\.now\(|(?<!def )utcnow\(", path.read_text())))}
    assert found == allowed
