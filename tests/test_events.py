from datetime import date, timedelta

import pytest

from conftest import MANAGER, TODAY, add_count, add_sales, named
from fme.db import admin_session, shop_session
from fme.events import add_event, close_day, closed_between, events_between, ny_holidays
from fme.inventory import cheese_check, save_sales
from fme.models import ClosedDay, Event, MenuItem
from fme.shop import Problem


@pytest.mark.parametrize("day, name", [
    (date(2026, 11, 26), "Thanksgiving Day"), (date(2026, 12, 25), "Christmas Day"),
    (date(2027, 1, 1), "New Year's Day"), (date(2026, 10, 31), "Halloween"), (date(2026, 2, 12), "Lincoln's Birthday")])
def test_ny_holidays(day, name):
    assert ny_holidays(day.year)[day] == [name]


def test_two_holidays_on_one_day_are_two_events():
    assert ny_holidays(2027)[date(2027, 2, 15)] == ["Washington's Birthday"]  # not joined with Susan B. Anthony Day
    assert all(";" not in name for names in ny_holidays(2027).values() for name in names)


def test_holidays_and_added_events_together(quiet):
    add_event(quiet, "game", "Bills vs. Jets", date(2027, 1, 1))
    add_event(quiet, "super_bowl", "", date(2027, 2, 14))
    found = events_between(quiet, date(2026, 12, 25), date(2027, 2, 14))
    assert [event.name for event in found[date(2027, 1, 1)]] == ["New Year's Day", "Bills vs. Jets"]
    assert [event.group for event in found[date(2027, 1, 1)]] == ["new year's day", "game"]
    assert [event.group for event in found[date(2027, 2, 14)]] == ["valentine's day", "super_bowl"]


def test_a_holiday_saved_by_an_older_seed_is_not_shown_twice(quiet):
    quiet.add(Event(name="Christmas Day", kind="holiday", event_date=date(2026, 12, 25)))
    quiet.flush()
    assert len(events_between(quiet, TODAY, TODAY + timedelta(days=2))[date(2026, 12, 25)]) == 1


def test_mistakes(quiet):
    add_event(quiet, "custom", "Street fair", TODAY)
    close_day(quiet, TODAY, "")
    add_sales(quiet, TODAY - timedelta(days=1), large_cheese=1)
    pie = named(quiet, MenuItem, "Large cheese").id
    for wrong in (lambda: add_event(quiet, "custom", "street fair", TODAY), lambda: add_event(quiet, "game", "", TODAY),
                  lambda: add_event(quiet, "holiday", "Mine", TODAY), lambda: close_day(quiet, TODAY, "Again"),
                  lambda: close_day(quiet, TODAY - timedelta(days=1), "Sold pies"),
                  lambda: save_sales(quiet, TODAY, {pie: 3}, TODAY)):
        with pytest.raises(Problem):
            wrong()


def test_the_cheese_check_expects_no_sales_on_a_closed_day(quiet):
    add_count(quiet, TODAY - timedelta(days=8), "Mozzarella", 60)
    add_count(quiet, TODAY - timedelta(days=1), "Mozzarella", 50)
    close_day(quiet, TODAY - timedelta(days=3), "Closed")
    assert len(cheese_check(quiet, TODAY).missing_days) == 6


def test_the_page_adds_and_removes(quiet, log_in, nine_am):
    maria = log_in(MANAGER)
    assert maria.post("/events", data={"kind": "game", "name": "Bills vs. Jets", "day": "2027-01-03"}).status_code == 302
    assert maria.post("/events/closed", data={"closed_day": "2026-12-25", "reason": "Christmas"}).status_code == 302
    page = maria.get("/events").text
    assert "Bills vs. Jets" in page and "Not counted yet" in page and "Christmas" in page
    assert "Closed Friday (Christmas)" in maria.get("/dough").text.replace("closed", "Closed")
    maria.post(f"/events/{quiet.query(Event.id).scalar()}/delete")
    maria.post(f"/events/closed/{quiet.query(ClosedDay.id).scalar()}/delete")
    quiet.expire_all()
    assert quiet.query(Event).count() == quiet.query(ClosedDay).count() == 0
    assert maria.post("/events", data={"kind": "game", "name": "", "day": "2027-01-03"}).status_code == 400


def test_another_shops_events_and_closed_days_stay_theirs(engine, quiet, other_shop, log_in):
    with admin_session(engine) as session:
        theirs = [Event(restaurant_id=other_shop[0], name="Their party", kind="custom", event_date=TODAY),
                  ClosedDay(restaurant_id=other_shop[0], day=TODAY, reason="Their day")]
        session.add_all(theirs)
        session.commit()
        event_id, closed_id = (row.id for row in theirs)
    assert events_between(quiet, TODAY, TODAY) == {} and closed_between(quiet, TODAY, TODAY) == {}
    maria = log_in(MANAGER)
    assert maria.post(f"/events/{event_id}/delete").status_code == 404
    assert maria.post(f"/events/closed/{closed_id}/delete").status_code == 404
    with shop_session(engine, other_shop[0]) as session:
        assert list(closed_between(session, TODAY, TODAY).values()) == ["Their day"]
