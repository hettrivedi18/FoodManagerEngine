import re
from datetime import date, timedelta
from io import BytesIO

import pytest
from sqlalchemy import select

from conftest import MANAGER, TODAY, add_sales
from fme.events import ask_about_holidays, close_day
from fme.models import ClosedDay, DailySale, RestaurantSettings, SalesUpload

FIRST = date(2026, 9, 1)


@pytest.fixture
def maria(quiet, log_in, nine_am):
    return log_in(MANAGER)


def history(days, first=FIRST, item="Cheese"):
    return "date,item,size,quantity\n" + "".join(
        f"{first + timedelta(days=n)},{item},Large,{10 * ((first + timedelta(days=n)).weekday() + 1)}\n" for n in range(days))


def upload(client, text):
    return client.post("/forecast/upload", data={"file": (BytesIO(text.encode()), "sales.csv")})


def save(client, reply, **extra):
    """Send the preview's own choices back, as pressing Save does."""
    page = client.get(reply.location).text
    chosen = {name: re.search(r'value="(\w+)" selected', menu).group(1)
              for name, menu in re.findall(r'<select id="(match_\d+)"(.*?)</select>', page, re.S) if " selected" in menu}
    return client.post(reply.location, data={**chosen, **extra}, follow_redirects=True)


def test_upload_preview_save_and_train(quiet, maria):
    reply = upload(maria, history(112))
    preview = maria.get(reply.location).text
    assert "112 days" in preview and "Save and train" in preview
    assert quiet.query(DailySale).count() == 0  # nothing until it's saved
    page = save(maria, reply).text
    assert "Trained on 112 days (Sep 1 – Dec 21). Ready." in page
    assert quiet.query(DailySale).count() == 112
    assert maria.get(reply.location).status_code == 302  # it can't be saved twice


def test_a_short_history_says_learning(quiet, maria):
    page = save(maria, upload(maria, history(21, date(2026, 12, 2)))).text
    assert "Trained on 21 days (Dec 2 – Dec 22). Learning: 3 of 6 weeks of data." in page
    for path in ("/forecast", "/forecast/week"):
        assert "Learning: 3 of 6 weeks of data" in maria.get(path).text


def test_a_changed_match_is_shown_again_before_saving(quiet, maria):
    reply = upload(maria, history(3, item="House special"))
    assert "Update the preview" in maria.get(reply.location).text
    pie = quiet.scalar(select(DailySale.menu_item_id).limit(1)) or 1
    assert "Matching updated" in maria.post(reply.location, data={"match_0": pie}, follow_redirects=True).text
    assert quiet.query(DailySale).count() == 0
    save(maria, reply)
    assert quiet.query(DailySale).count() == 3


def test_missing_days_marked_closed_one_by_one_or_by_weekday(quiet, maria):
    lines = [line for line in history(35).splitlines(True)
             if not line[:4].isdigit() or date.fromisoformat(line[:10]).weekday() != 0 and "09-10" not in line]
    save(maria, upload(maria, "".join(lines)), closed="2026-09-10", closed_weekday="0")
    closed = set(quiet.scalars(select(ClosedDay.day)))
    assert closed == {date(2026, 9, 10), *(date(2026, 9, 7) + timedelta(weeks=n) for n in range(5))} - {date(2026, 10, 5)}


def test_mistakes_in_the_file_are_listed_and_never_run_as_html(quiet, maria):
    page = maria.get(upload(maria, "date,item,size,quantity\n<b>x</b>,Cheese,Large,3\n2026-12-01,<i>y</i>,,1\n").location).text
    assert "Line 2" in page and "&lt;b&gt;x&lt;/b&gt;" in page and "<b>x</b>" not in page and "<i>y</i>" not in page
    assert "Save and train" not in page
    assert upload(maria, "nothing useful").status_code == 400
    assert maria.post("/forecast/upload").status_code == 400


def test_a_file_over_the_limit_is_refused(maria):
    assert upload(maria, "x" * (2 * 1024 * 1024 + 10)).status_code == 400
    assert upload(maria, "x" * (4 * 1024 * 1024)).status_code == 413
    assert maria.post("/forecast/holidays", data={"holiday": "x" * 100_000}).status_code == 413


def test_cancel_an_upload(quiet, maria):
    reply = upload(maria, history(3))
    maria.post(reply.location + "/delete")
    assert quiet.query(SalesUpload).count() == 0 and maria.get(reply.location).status_code == 404


def test_day_page(quiet, maria):
    for weeks in (1, 2, 3):
        add_sales(quiet, date(2026, 12, 26) - timedelta(weeks=weeks), large_cheese=40, medium_cheese=10)
    quiet.commit()
    page = maria.get("/forecast?day=2026-12-26").text
    for text in ("Saturday, Dec 26", "likely 50 to 50", "$860", "40 large + 10 medium dough balls", "Make them Thu, Dec 24",
                 "34.4 lb", "Based on past Saturdays"):  # mozzarella: (40 x 12 + 10 x 7) / 16
        assert text in page, text
    assert "Thursday, Dec 24" in maria.get("/forecast").text  # opens on tomorrow


@pytest.mark.parametrize("day, status", [("2026-12-23", 200), ("2027-01-06", 200), ("2027-01-07", 400),
                                         ("2026-12-22", 400), ("soon", 400)])
def test_days_outside_the_14_are_refused(maria, day, status):
    assert maria.get(f"/forecast?day={day}").status_code == status


def test_week_page(quiet, maria):
    for n in range(1, 22):
        day = TODAY - timedelta(days=n)
        add_sales(quiet, day, large_cheese=10 * (day.weekday() + 1))
    close_day(quiet, date(2026, 12, 25), "Christmas Day")
    quiet.commit()
    page = maria.get("/forecast/week").text
    for text in ("Sunday looks busiest", "Monday slowest", "230", "Closed: Christmas Day", "No sales entered for those days",
                 "Christmas Eve (not counted yet)", "100%"):
        assert text in page, text


def test_seeded_shop_and_empty_shop_open(quiet, maria):
    assert "Not enough sales yet" in maria.get("/forecast").text
    assert "Too few sales so far" in maria.get("/forecast/week").text
    assert "No sales yet" in maria.get("/forecast/upload").text


def test_the_seeded_shop(app, log_in, nine_am):
    maria = log_in(MANAGER)
    for path in ("/forecast", "/forecast/week", "/forecast/upload"):
        assert maria.get(path).status_code == 200
    assert "Learning" not in maria.get("/forecast").text


# ---------- Closed holidays ----------

def test_holidays_picked_in_setup_become_closed_days(quiet, maria):
    for n in range(1, 22):
        add_sales(quiet, TODAY - timedelta(days=n), large_cheese=20)
    quiet.commit()
    assert "Which holidays do you close for?" in maria.get("/forecast").text
    picked = ["2026-12-25", "2027-11-25"]
    maria.post("/forecast/holidays", data={"holiday": picked})
    assert {row.day.isoformat(): row.reason for row in quiet.scalars(select(ClosedDay))} == {
        "2026-12-25": "Christmas Day", "2027-11-25": "Thanksgiving Day"}
    page = maria.get("/forecast?day=2026-12-25").text
    assert "Closed: Christmas Day" in page and "Which holidays" not in page


def test_no_holidays_is_an_answer_and_it_is_asked_again_a_year_later(quiet, maria):
    maria.post("/forecast/holidays")
    quiet.expire_all()
    assert quiet.scalar(select(RestaurantSettings.closed_holidays_through)) == TODAY + timedelta(days=365)
    assert not ask_about_holidays(quiet, TODAY + timedelta(days=335))
    assert ask_about_holidays(quiet, TODAY + timedelta(days=336))


def test_picking_a_day_that_is_already_closed_or_not_a_holiday(quiet, maria):
    close_day(quiet, date(2026, 12, 25), "Family")
    quiet.commit()
    assert maria.post("/forecast/holidays", data={"holiday": "2026-12-25"}).status_code == 302
    assert quiet.scalars(select(ClosedDay.reason)).all() == ["Family"]
    for wrong in ("2026-12-28", "x"):
        assert maria.post("/forecast/holidays", data={"holiday": wrong}).status_code == 400
