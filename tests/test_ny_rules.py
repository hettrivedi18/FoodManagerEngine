"""One test per New York rule, with known answers. Weeks run from Monday, Jan 4, 2027."""
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from fme.models import RestaurantSettings
from fme.ny_rules import Block, Rules, minor_warnings, sick_minutes_earned, warnings
from fme.pay import week_pay

MONDAY = date(2027, 1, 4)
MON, TUE, WED, THU, FRI, SAT, SUN = range(7)


@pytest.fixture
def rules(quiet):
    return Rules(quiet)


def shift(weekday, starts, ends, rest=0, sent_home=False):
    """shift(TUE, 14, 22, rest=45). Hours can be fractions, and past 24 means the next day."""
    midnight = datetime.combine(MONDAY + timedelta(days=weekday), datetime.min.time())
    return Block(midnight + timedelta(hours=starts), midnight + timedelta(hours=ends),
                 round((ends - starts) * 60), rest, sent_home)


def named(rules, blocks, wage=1800, **extra):
    return [warning.rule for warning in warnings(rules, blocks, wage, **extra)]


def test_minimum_wage(rules, quiet):
    day = [shift(MON, 10, 15)]
    assert named(rules, day, 1599) == ["Minimum wage"]
    assert named(rules, day, 1600) == []
    quiet.get(RestaurantSettings, 1).wage_region = "downstate"
    quiet.flush()
    assert named(Rules(quiet), day, 1600) == ["Minimum wage"]
    assert named(Rules(quiet), day, 1700) == []


def test_overtime(rules):
    forty = [shift(day, 9, 17.5, rest=30) for day in range(5)]
    assert named(rules, forty) == [] and week_pay(rules, 1800, forty, MONDAY).total == Decimal("720.00")
    forty_five = [shift(day, 9, 18.5, rest=30) for day in range(5)]
    pay = week_pay(rules, 1800, forty_five, MONDAY)
    assert named(rules, forty_five) == ["Overtime"]
    assert (pay.overtime_minutes, pay.regular, pay.overtime, pay.total) == (300, 720, 135, Decimal("855.00"))


def test_spread_of_hours(rules):
    split = [shift(FRI, 10, 14), shift(FRI, 17, 21)]
    pay = week_pay(rules, 1800, split, MONDAY)
    assert named(rules, split) == ["Spread of hours"]
    assert (pay.spread, pay.total) == (16, Decimal("160.00"))
    ten_hours = [shift(FRI, 10, 14), shift(FRI, 16, 20)]
    assert named(rules, ten_hours) == [] and week_pay(rules, 1800, ten_hours, MONDAY).spread == 0


@pytest.mark.parametrize("starts, ends, needed", [
    (10, 18, 30), (14, 22, 45), (13, 20, 45), (10, 20, 50), (10, 19, 30), (17, 25, 45), (5, 12, 45),
    (10, 16, 0), (16, 22, 0)])
def test_meal_breaks(rules, starts, ends, needed):
    def meal(rest):
        return "Meal break" in named(rules, [shift(TUE, starts, ends, rest)])
    assert not meal(needed)
    if needed:
        assert meal(needed - 1)


def test_call_in_pay(rules):
    sent_home = [shift(WED, 17, 18, sent_home=True)]
    pay = week_pay(rules, 1650, sent_home, MONDAY)
    assert named(rules, sent_home, 1650) == ["Call-in pay"]
    assert (pay.regular, pay.call_in, pay.total) == (Decimal("16.50"), 32, Decimal("48.50"))
    assert week_pay(rules, 1650, [shift(WED, 17, 20, sent_home=True)], MONDAY).call_in == 0
    two_shifts = [shift(WED, 11, 13), shift(WED, 17, 18, sent_home=True)]
    assert week_pay(rules, 1650, two_shifts, MONDAY).call_in == 48  # 6 hours guaranteed, 3 worked
    assert named(rules, [shift(WED, 17, 19)]) == ["Call-in pay"]  # planned too short


def minor(rules, blocks, **extra):
    return [warning.text for warning in minor_warnings(rules, blocks, **extra)]


def test_minors_in_a_school_week(rules):
    assert minor(rules, [shift(TUE, 17, 21.5)]) == ["Tue: 4.5 hours, minors can work 4"]
    assert minor(rules, [shift(TUE, 17, 21), shift(FRI, 14, 22), shift(SAT, 14, 22)]) == []
    assert minor(rules, [shift(SUN, 18, 22.5)]) == ["Sun: ends after 10 PM on a school night"]
    assert minor(rules, [shift(FRI, 18, 24)]) == []
    assert minor(rules, [shift(FRI, 18, 24.5)]) == ["Fri: ends after midnight"]
    assert minor(rules, [shift(SAT, 5.5, 10)]) == ["Sat: starts before 6 AM"]
    busy = [shift(day, 16, 20) for day in (MON, TUE)] + [shift(day, 12, 19) for day in (FRI, SAT, SUN)]
    assert minor(rules, busy) == ["29 hours this week, minors can work 28"]
    assert "7 days this week, minors can work 6" in minor(rules, [shift(day, 16, 18) for day in range(7)])


def test_minors_with_no_school(rules):
    assert minor(rules, [shift(TUE, 14, 22)], school_out=True) == []
    assert minor(rules, [shift(TUE, 13, 22)], school_out=True) == ["Tue: 9 hours, minors can work 8"]
    late_sunday = [shift(SUN, 18, 23)]
    assert minor(rules, late_sunday, school_out=True) == ["Sun: ends after 10 PM on a school night"]
    assert minor(rules, late_sunday, school_out=True, school_out_next_week=True) == []


def test_sick_leave(rules):
    def hours(worked, people=7):
        return sick_minutes_earned(rules, worked * 60, people, MONDAY) / 60
    assert (hours(90), hours(1200), hours(1300)) == (3, 40, 40)
    assert (hours(1800, people=99), hours(1800, people=100)) == (40, 56)


def test_salaried_people_only_get_meal_warnings(rules):
    assert named(rules, [shift(day, 9, 20) for day in range(6)], None) == ["Meal break"] * 6


def test_a_new_rate_starts_on_its_date(quiet, rules):
    rules._saved["ny_minimum_wage"].append((date(2027, 3, 1), {"upstate": "16.55", "downstate": "17.60"}))
    assert rules.minimum_wage(date(2027, 2, 28)) == 16
    assert rules.minimum_wage(date(2027, 3, 1)) == Decimal("16.55")
