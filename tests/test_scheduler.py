from datetime import datetime, time

import pytest
from sqlalchemy import select

from fme.db import admin_session
from fme.models import ForecastBacktest, MorningBrief, RestaurantSettings
from fme.scheduler import tick


@pytest.fixture
def at(engine, monkeypatch):
    """at(month, day, hour, minute, year=2027) runs the scheduler at that UTC time."""
    def at(*moment, year=2027):
        monkeypatch.setattr("fme.shop.utcnow", lambda: datetime(year, *moment))
        tick(engine)
    return at


def saved(engine, model, column):
    with admin_session(engine) as session:
        return [tuple(row) for row in session.execute(select(model.restaurant_id, column).order_by(model.id))]


def briefs(engine):
    return [(shop, day.isoformat()) for shop, day in saved(engine, MorningBrief, MorningBrief.brief_date)]


def test_9_am_in_each_shops_own_time_zone(engine, pizzo, other_shop, at):
    with admin_session(engine) as session:
        session.add(RestaurantSettings(restaurant_id=other_shop[0], sales_tax_rate=0, wage_region="upstate",
                                       time_zone="America/Los_Angeles"))
        session.commit()
    at(1, 5, 13, 59)
    assert briefs(engine) == []
    at(1, 5, 14, 0)  # 9:00 in Buffalo, 6:00 in Los Angeles
    assert briefs(engine) == [(pizzo, "2027-01-05")]
    at(1, 5, 17, 0)
    assert briefs(engine) == [(pizzo, "2027-01-05"), (other_shop[0], "2027-01-05")]


def test_still_9_am_after_the_clocks_change(engine, pizzo, at):
    at(3, 13, 14, 0)
    at(3, 14, 12, 59)  # 8:59 AM, now on summer time
    assert briefs(engine) == [(pizzo, "2027-03-13")]
    at(3, 14, 13, 0)
    assert briefs(engine) == [(pizzo, "2027-03-13"), (pizzo, "2027-03-14")]


def test_once_a_day_and_catches_up_after_a_late_start(engine, pizzo, at):
    for minute in (30, 31):
        at(1, 5, 20, minute)
    assert briefs(engine) == [(pizzo, "2027-01-05")]


def test_a_shop_without_settings_is_not_skipped(engine, other_shop, at):
    at(1, 5, 9, 0)
    assert briefs(engine) == [(other_shop[0], "2027-01-05")]


def test_the_managers_own_check_time(engine, pizzo, at):
    with admin_session(engine) as session:
        session.scalar(select(RestaurantSettings)).morning_check_time = time(7, 30)
        session.commit()
    at(1, 5, 12, 30)
    assert briefs(engine) == [(pizzo, "2027-01-05")]


def test_retrains_once_a_night_at_3_am(engine, pizzo, at):
    at(12, 23, 7, 59, year=2026)
    assert saved(engine, ForecastBacktest, ForecastBacktest.trained_on) == []
    at(12, 23, 8, 0, year=2026)
    at(12, 23, 8, 1, year=2026)
    assert len(saved(engine, ForecastBacktest, ForecastBacktest.trained_on)) == 3  # one per method; Pizzo has no small sellers
    at(12, 24, 8, 0, year=2026)
    assert len(saved(engine, ForecastBacktest, ForecastBacktest.trained_on)) == 6


def test_one_shops_problem_does_not_stop_the_others(engine, pizzo, other_shop, at, monkeypatch):
    from fme import scheduler
    with admin_session(engine) as session:
        session.add(RestaurantSettings(restaurant_id=other_shop[0], sales_tax_rate=0, wage_region="upstate",
                                       time_zone="America/New_York"))
        session.commit()
    real = scheduler.run_morning_check
    monkeypatch.setattr(scheduler, "run_morning_check", lambda session, day: 1 / 0 if session.restaurant_id == pizzo
                        else real(session, day))
    at(1, 5, 15, 0)
    assert briefs(engine) == [(other_shop[0], "2027-01-05")]
