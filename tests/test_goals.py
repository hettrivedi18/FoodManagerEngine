from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from conftest import MANAGER, TODAY, add_sales, add_shift
from fme.goals import food_cost_percent, results, sales_dollars, set_goal, sold, waste_dollars
from fme.models import DoughBatch
from fme.pay import labor_cost
from fme.shop import Problem

YESTERDAY = TODAY - timedelta(days=1)
NOW = datetime(2026, 12, 23, 14, 0)


def result(session, metric, target, period="day"):
    set_goal(session, metric, period, Decimal(target))
    return next(result for result in results(session, TODAY) if result.goal.metric == metric)


def test_sales_and_food_cost(quiet):
    add_sales(quiet, YESTERDAY, large_cheese=10, large_pepperoni=10)
    pies = sold(quiet, YESTERDAY, YESTERDAY)
    assert sales_dollars(pies) == Decimal("379.80")
    assert food_cost_percent(pies) == Decimal("19.5")  # $74.045 of $379.80


@pytest.mark.parametrize("metric, target, hit, miss_by", [
    ("sales", "379.80", True, "0"), ("sales", "379.79", True, "0.01"), ("sales", "400", False, "20.20"),
    ("food_cost_pct", "19.5", True, "0"), ("food_cost_pct", "26", True, "6.5"), ("food_cost_pct", "19", False, "0.5")])
def test_hit_or_miss(quiet, metric, target, hit, miss_by):
    add_sales(quiet, YESTERDAY, large_cheese=10, large_pepperoni=10)
    found = result(quiet, metric, target)
    assert (found.hit, found.miss_by) == (hit, Decimal(miss_by))


def test_weekly_goals_cover_the_7_days_before_today(quiet):
    for days in (0, 1, 7, 8):
        add_sales(quiet, TODAY - timedelta(days=days), large_cheese=1)
    assert result(quiet, "sales", "30", "week").value == Decimal("35.98")


def test_12_tossed_large_balls_cost_5_35(quiet):
    quiet.add(DoughBatch(made_on=YESTERDAY, size="large", balls=84, balls_left=0, balls_tossed=12,
                         tossed_on=YESTERDAY))
    quiet.flush()
    assert waste_dollars(quiet, YESTERDAY, YESTERDAY) == Decimal("5.35")
    assert waste_dollars(quiet, TODAY, TODAY) == 0


def test_no_value_is_neither_hit_nor_missed(quiet):
    assert (result(quiet, "sales", "2000").hit, result(quiet, "sales", "2000").why) == (None, "No sales entered")
    assert result(quiet, "labor_cost_pct", "28").hit is None


def test_labor_cost_counts_hourly_staff_and_their_overtime(quiet):
    add_sales(quiet, YESTERDAY, large_cheese=100)  # $1,799.00
    add_shift(quiet, "Dee", YESTERDAY, "14:00", "22:00", rest=45)    # 7.25 h at $18.00 = $130.50
    add_shift(quiet, "Maria", YESTERDAY, "10:00", "17:00", rest=30)  # salaried
    assert labor_cost(quiet, YESTERDAY, YESTERDAY, NOW) == Decimal("130.50")
    assert result(quiet, "labor_cost_pct", "28").value == Decimal("7.3")
    last_week = TODAY - timedelta(days=9)  # Monday, Dec 14
    for days in range(5):
        add_shift(quiet, "Sam", last_week + timedelta(days=days), "08:00", "17:00")  # 45 h at $19.00
    friday = last_week + timedelta(days=4)
    assert labor_cost(quiet, last_week, friday, NOW) == Decimal("902.50")
    assert labor_cost(quiet, friday, friday, NOW) == Decimal("218.50")  # 4 h + 5 h overtime


def test_impossible_goals(quiet):
    for metric, period, target in [("sales", "day", 0), ("food_cost_pct", "day", 101), ("waste", "month", 5),
                                   ("tips", "day", 5)]:
        with pytest.raises(Problem):
            set_goal(quiet, metric, period, Decimal(target))


def test_goals_form_saves_changes_and_removes(quiet, log_in):
    maria = log_in(MANAGER)
    periods = {f"period_{metric}": "day" for metric in ("sales", "food_cost_pct", "labor_cost_pct", "waste")}
    maria.post("/goals", data={**periods, "sales": "$2,000", "food_cost_pct": "26%"})
    assert [found.goal.target for found in results(quiet, TODAY)] == [2000, 26]
    quiet.rollback()
    maria.post("/goals", data={**periods, "sales": "2100"})
    quiet.expire_all()
    assert [found.goal.target for found in results(quiet, TODAY)] == [2100]
    assert maria.post("/goals", data={**periods, "sales": "lots"}).status_code == 400
