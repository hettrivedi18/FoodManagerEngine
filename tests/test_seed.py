from collections import defaultdict
from datetime import date, datetime, timedelta
from statistics import mean

import pytest
from sqlalchemy import func, select

from conftest import END_DATE
from fme.db import admin_session, shop_session
from fme.events import ask_about_holidays
from fme.inventory import cheese_check
from fme.models import (
    DailySale, Deal, Event, Ingredient, MenuItem, Request, Restaurant, Schedule, StaffProfile, User,
)
from fme.morning import find_brief
from fme.seed import seed
from fme.shop import shop_now


def daily_totals(engine, shop, pie=None):
    query = select(DailySale.sold_on, func.sum(DailySale.quantity)).group_by(DailySale.sold_on)
    if pie:
        query = query.join(MenuItem, MenuItem.id == DailySale.menu_item_id).where(MenuItem.name == pie)
    with shop_session(engine, shop) as session:
        return dict(session.execute(query).all())


def test_people_and_menu(engine, pizzo):
    with shop_session(engine, pizzo) as session:
        roles = session.scalars(select(User.role)).all()
        assert (roles.count("manager"), roles.count("staff")) == (1, 6)
        assert len(set(session.scalars(select(StaffProfile.job)))) == 6
        assert session.scalar(select(func.count()).select_from(Ingredient)) == 8
        assert session.scalar(select(func.count()).select_from(MenuItem)) == 4
        assert all(u.password_hash is None for u in session.scalars(select(User)))


def test_120_days_plus_the_super_bowl_weeks(engine, pizzo):
    days = set(daily_totals(engine, pizzo))
    recent = {END_DATE - timedelta(days=n) for n in range(120)}
    super_bowl = {date(2026, 2, 2) + timedelta(days=n) for n in range(14)}
    assert days == recent | super_bowl


def test_sales_patterns(engine, pizzo):
    totals = daily_totals(engine, pizzo)
    with shop_session(engine, pizzo) as session:
        events = {e.event_date for e in session.scalars(select(Event))}
        games = set(session.scalars(select(Event.event_date).where(Event.name.like("Bills%"))))
    by_weekday = defaultdict(list)
    for day, total in totals.items():
        if day not in events:
            by_weekday[day.weekday()].append(total)
    usual = {weekday: mean(values) for weekday, values in by_weekday.items()}

    assert min(usual[4], usual[5]) > 1.2 * max(usual[d] for d in (0, 1, 2, 3, 6))
    played = [d for d in games if d in totals and d != date(2026, 11, 26)]
    assert len(played) == 6
    assert all(totals[d] > 1.1 * usual[d.weekday()] for d in played)
    assert totals[date(2026, 2, 8)] > 1.7 * usual[6]
    assert totals[date(2026, 11, 26)] < 0.8 * usual[3]  # Thanksgiving, even with a game


def test_two_past_deals_lifted_sales(engine, pizzo):
    with shop_session(engine, pizzo) as session:
        deals = [
            (d, session.get(MenuItem, d.items[0]["menu_item_id"]).name) for d in session.scalars(select(Deal))
        ]
    assert len(deals) == 2
    for deal, pie in deals:
        assert deal.status == "ended" and deal.ends_on <= END_DATE
        sales = {d: q for d, q in daily_totals(engine, pizzo, pie).items() if d.weekday() in deal.weekdays}
        during = [q for d, q in sales.items() if deal.starts_on <= d <= deal.ends_on]
        outside = [q for d, q in sales.items() if not deal.starts_on <= d <= deal.ends_on]
        assert len(during) == 4
        assert mean(during) > 1.3 * mean(outside)


def test_used_18_lb_too_much_mozzarella(engine, pizzo):
    with shop_session(engine, pizzo) as session:
        check = cheese_check(session, END_DATE)
    assert check.over == 18 and check.missing_days == []


def test_reset_is_repeatable_and_leaves_other_shops_alone(engine, pizzo):
    with admin_session(engine) as session:
        other = Restaurant(slug="other", name="Other")
        session.add(other)
        session.flush()
        session.add(User(restaurant_id=other.id, email="x@other.example", name="X", role="manager"))
        session.commit()
        other_id = other.id
    before = daily_totals(engine, pizzo)

    with pytest.raises(SystemExit, match="--reset"):
        seed(engine, END_DATE)
    assert seed(engine, END_DATE, reset=True) == pizzo

    assert daily_totals(engine, pizzo) == before
    with shop_session(engine, other_id) as session:
        assert session.scalars(select(User.name)).all() == ["X"]


def test_a_failed_reset_changes_nothing(engine, pizzo, monkeypatch):
    before = daily_totals(engine, pizzo)
    monkeypatch.setattr("fme.seed.DEALS", [("broken",)])
    with pytest.raises(ValueError):
        seed(engine, END_DATE, reset=True)
    assert daily_totals(engine, pizzo) == before


@pytest.mark.parametrize("days", range(7))
def test_shifts_and_requests_for_any_day_of_the_week(engine, days):
    shop = seed(engine, END_DATE + timedelta(days=days))
    with shop_session(engine, shop) as session:
        assert sorted(session.scalars(select(Schedule.status))) == ["draft"] + ["published"] * 5
        kinds = set(session.scalars(select(Request.kind)))
        assert kinds >= {"time_off", "pay_advance"}
        assert ("sick" in kinds) == (days != 4)  # today is Sunday: no shifts left this week


def test_the_demo_tells_the_same_story_on_any_day(engine, monkeypatch):
    briefs = []
    for day in range(7):  # the real clock moves through a week, months later
        monkeypatch.setattr("fme.shop.utcnow", lambda day=day: datetime(2027, 3, 1 + day, 22, 0))
        monkeypatch.setattr("fme.seed.date", type("Clock", (date,), {"today": classmethod(lambda cls: date(2027, 3, 1))}))
        shop = seed(engine, reset=day > 0, demo=True)
        with shop_session(engine, shop) as session:
            assert shop_now(session) == datetime(2026, 11, 20, 9, 5)
            assert not ask_about_holidays(session, date(2026, 11, 20))
            assert sorted(session.scalars(select(Schedule.status))) == ["draft"] + ["published"] * 5
            briefs.append([(entry["tone"], entry["title"], entry["text"])
                           for entry in find_brief(session, date(2026, 11, 20)).lines])
    assert all(brief == briefs[0] for brief in briefs)
    text = " ".join(f"{title} {rest}" for _, title, rest in briefs[0])
    for part in ("Bills home game vs. Dolphins", "dough balls tonight for Sunday.", "Mozzarella is short for Sunday.",
                 '"Family night: 2 large cheese for $28" ends Sunday.'):
        assert part in text, part
    assert "called in sick" not in text  # Dee does that live in the demo video


def test_only_the_demo_stops_the_clock(engine, pizzo, monkeypatch):
    monkeypatch.setattr("fme.shop.utcnow", lambda: datetime(2027, 3, 1, 22, 0))
    with shop_session(engine, pizzo) as session:
        assert shop_now(session) == datetime(2027, 3, 1, 17, 0)
