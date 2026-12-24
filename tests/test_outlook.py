"""Known sales in, known day and week out. The sums are worked out by hand in the comments."""
from datetime import date, timedelta
from decimal import Decimal

import pytest

import fme.forecast as model
from conftest import TODAY, add_count, add_sales, add_shift, named, two_sizes
from fme.costing import FLOUR, YEAST
from fme.dough import dough_plan
from fme.events import close_day
from fme.forecast import History
from fme.models import Deal, DealSale, DoughBatch, MenuItem, StaffingRule
from fme.outlook import (
    accuracy, check_day, day_outlook, pies_range, show_span, trained_on, usual_miss, week_outlook,
)
from fme.shop import Problem

SATURDAY = TODAY + timedelta(days=3)  # Dec 26
SUNDAY, MONDAY = TODAY + timedelta(days=4), TODAY + timedelta(days=5)


def ago(days):
    return TODAY - timedelta(days=days)


def saturdays(session, weeks=3):
    for n in range(1, weeks + 1):
        add_sales(session, SATURDAY - timedelta(weeks=n),
                  large_cheese=40, large_pepperoni=50, medium_cheese=10, medium_pepperoni=20)


def every_day(session, days, pies=lambda day: 10 * (day.weekday() + 1)):
    """Large cheese: 10 on Mondays up to 70 on Sundays, 280 a week."""
    for n in range(1, days + 1):
        add_sales(session, ago(n), large_cheese=pies(ago(n)))


# ---------- A day ----------

def test_a_known_day(quiet):
    saturdays(quiet)
    found = day_outlook(quiet, SATURDAY, TODAY)
    assert found.expected.total == 120 and two_sizes(found.expected.sizes) == {"large": 90, "medium": 30}
    assert [(item.name, pies) for item, pies in found.items] == [
        ("Large cheese", 40), ("Large pepperoni", 50), ("Medium cheese", 10), ("Medium pepperoni", 20)]
    assert found.money.sales == Decimal("2168.80")  # 40 x 17.99 + 50 x 19.99 + 10 x 13.99 + 20 x 15.49
    assert found.money.food_cost == Decimal("18.9")  # 408.91 / 2168.80
    assert found.range == (120, 120)


def test_ingredients_match_the_recipe_cards(quiet):
    saturdays(quiet)
    found = day_outlook(quiet, SATURDAY, TODAY)
    assert {ingredient.name: amount for ingredient, amount in found.needs.items()} == {
        "Pizza sauce": 660,                 # 90 x 6 oz + 30 x 4 oz
        "Mozzarella": Decimal("80.625"),    # (90 x 12 + 30 x 7) / 16 lb
        "Pepperoni": Decimal("11.875"),     # (50 x 3 + 20 x 2) / 16 lb
        "Large box": 90, "Medium box": 30}
    assert found.flour_lb == 89             # (90 x 22 + 30 x 13) x 60% / 16 = 88.875


def test_the_same_dough_as_the_dough_plan(quiet):
    saturdays(quiet)
    thursday = TODAY + timedelta(days=1)
    plan, found = dough_plan(quiet, thursday), day_outlook(quiet, SATURDAY, thursday)
    assert found.night == thursday and plan.days == [SATURDAY]
    assert plan.balls == found.expected.sizes and plan.need_lb == found.flour_lb


def test_the_dough_night_moves_around_a_closed_day(quiet):
    saturdays(quiet)
    close_day(quiet, TODAY + timedelta(days=1), "Christmas Eve")
    assert day_outlook(quiet, SATURDAY, TODAY).night == TODAY


def test_a_closed_day_and_a_day_with_no_history(quiet):
    saturdays(quiet)
    close_day(quiet, SATURDAY, "Day off")
    closed, unknown = day_outlook(quiet, SATURDAY, TODAY), day_outlook(quiet, SUNDAY, TODAY)
    assert closed.expected.closed == "Day off" and closed.money is unknown.money is None
    assert closed.needs == unknown.needs == {} and len(unknown.expected.missing) == 4


def test_extra_staff(quiet):
    saturdays(quiet)
    quiet.add(StaffingRule(job="driver", minimum=1, pies_per_person=50))  # 120 pies: 3 drivers
    add_shift(quiet, "Marcus", SATURDAY, "16:00", "22:00")
    [driver] = day_outlook(quiet, SATURDAY, TODAY).staff
    assert (driver.job, driver.need, driver.planned, driver.extra) == ("driver", 3, 1, 2)


@pytest.mark.parametrize("days, fine", [(-1, False), (0, True), (14, True), (15, False)])
def test_today_to_14_days_ahead(days, fine):
    if fine:
        check_day(ago(-days), TODAY)
    else:
        with pytest.raises(Problem, match="up to 14 days ahead: Wed, Dec 23 – Wed, Jan 6"):
            check_day(ago(-days), TODAY)


# ---------- Deals ----------

def pepperoni_deal(session, day, status):
    deal = Deal(title="2 large pepperoni for $30", price_cents=3000, status=status, starts_on=day, ends_on=day,
                items=[{"menu_item_id": named(session, MenuItem, "Large pepperoni").id, "quantity": 2}],
                weekdays=[day.weekday()])
    session.add(deal)
    session.flush()
    return deal


def test_deal_dollars_use_the_past_share_of_deal_orders(quiet):
    saturdays(quiet)
    last = SATURDAY - timedelta(weeks=1)
    quiet.add(DealSale(deal_id=pepperoni_deal(quiet, last, "ended").id, sold_on=last, quantity=10))  # of 25 possible
    pepperoni_deal(quiet, SATURDAY, "live")
    found = day_outlook(quiet, SATURDAY, TODAY)
    # 40% of the 25 possible orders, each $9.98 under the menu's $39.98
    assert found.money.sales == Decimal("2168.80") - Decimal("99.80") and found.money.full_price == []


def test_the_first_deal_counts_at_full_price_and_says_so(quiet):
    saturdays(quiet)
    pepperoni_deal(quiet, SATURDAY, "live")
    found = day_outlook(quiet, SATURDAY, TODAY)
    assert found.money.sales == Decimal("2168.80")
    assert found.money.full_price == ["2 large pepperoni for $30"]


# ---------- Range ----------

def test_the_range_while_learning_is_the_lowest_and_highest(quiet):
    for weeks, pies in enumerate([100, 110, 150], start=1):
        add_sales(quiet, SATURDAY - timedelta(weeks=weeks), large_cheese=pies)
    assert day_outlook(quiet, SATURDAY, TODAY).range == (100, 150)
    add_sales(quiet, SUNDAY - timedelta(weeks=1), large_cheese=9)
    assert day_outlook(quiet, SUNDAY, TODAY).range is None  # one Sunday says nothing about the spread


def test_the_range_covers_80_percent_of_the_last_4_weeks(quiet, monkeypatch):
    monkeypatch.setattr(model, "compare", lambda *_: {"linear": Decimal(1), "boosting": Decimal(2)})
    # 20 a day before. In the 4 test weeks: 3 days off by 50%, 5 by 10%, 20 exactly right. The 23rd of 28 is 10%.
    every_day(quiet, 84, lambda day: 30 if day >= ago(3) else 22 if day >= ago(8) else 20)
    history = History(quiet, TODAY, SATURDAY)
    assert usual_miss(history) == Decimal("0.1")
    assert pies_range(history, SATURDAY, 100, Decimal("0.1")) == (90, 110)
    assert pies_range(history, SATURDAY, 100, None) is None


# ---------- A week ----------

def test_a_known_week(quiet):
    every_day(quiet, 21)
    week = week_outlook(quiet, TODAY)
    assert [day.day for day in week.days] == [ago(-n) for n in range(7)]
    assert [day.expected.total for day in week.days] == [30, 40, 50, 60, 70, 10, 20]
    assert week.pies == 280 and week.sales == Decimal("5037.20")  # 280 x 17.99
    assert week.food_cost == Decimal("18.6")
    assert (week.busiest.day, week.slowest.day) == (SUNDAY, MONDAY)
    assert (week.last_week.days, week.last_week.sold, week.last_week.percent) == (7, 280, 0)
    assert week.last_year is None
    assert [event.name for event in week.days[2].events] == ["Christmas Day"]


def test_against_last_week_and_last_year(quiet):
    every_day(quiet, 21)
    for n in range(7):  # Dec 24 to 30, 2025, five times as busy
        day = ago(364 - n)
        add_sales(quiet, day, large_cheese=50 * (day.weekday() + 1))
    week = week_outlook(quiet, TODAY)
    # Those raise each weekday's average from x to 2x, except on Christmas Eve and Christmas Day: 420 + 70
    assert week.pies == 490
    assert (week.last_week.sold, week.last_week.percent) == (280, 75)
    assert (week.last_year.sold, week.last_year.percent) == (1400, -65)


def test_only_days_on_both_sides_are_compared(quiet):
    every_day(quiet, 21)
    close_day(quiet, TODAY + timedelta(days=2), "Christmas Day")
    week = week_outlook(quiet, TODAY)
    assert week.pies == 230 and len(week.open_days) == 6
    assert (week.last_week.days, week.last_week.sold, week.last_week.percent) == (6, 230, 0)


def test_what_to_order_for_the_week(quiet):
    every_day(quiet, 21)
    add_count(quiet, ago(1), "Mozzarella", 50)
    add_count(quiet, ago(1), FLOUR, 61)
    needs = {need.ingredient.name: need for need in week_outlook(quiet, TODAY).needs}
    assert YEAST not in needs and "Pepperoni" not in needs
    assert (needs["Mozzarella"].need, needs["Mozzarella"].packs) == (210, 8)  # 280 x 12 oz; 160 lb short
    assert (needs[FLOUR].need, needs[FLOUR].packs) == (231, 4)  # 280 x 22 oz x 60%; 170 lb short
    assert needs["Large box"].have is None and needs["Large box"].packs == 0  # never counted


def test_dough_already_made_tonight_needs_no_more_flour(quiet):
    every_day(quiet, 21)
    quiet.add(DoughBatch(made_on=TODAY, size="large", balls=50, balls_left=50))  # all of Friday's
    quiet.flush()
    assert week_outlook(quiet, TODAY).needs[0].need == Decimal("189.75")  # 230 x 22 oz x 60%


def test_a_week_with_no_sales_at_all(quiet):
    week = week_outlook(quiet, TODAY)
    assert (week.pies, week.sales, week.food_cost, week.busiest, week.needs) == (0, 0, None, None, [])
    assert accuracy(quiet, TODAY) is None and trained_on(quiet, TODAY) is None


# ---------- Accuracy ----------

def test_accuracy_by_hand(quiet):
    every_day(quiet, 28, lambda day: {ago(2): 10, ago(5): 30}.get(day, 20))
    found = accuracy(quiet, TODAY)
    assert found.days[2] == (ago(5), 20, 30) and found.days[5] == (ago(2), 20, 10)
    assert found.percent == 86  # off by 20 of 140


def test_accuracy_never_learns_from_the_day_itself(quiet):
    every_day(quiet, 28, lambda day: 500 if day >= ago(7) else 20)
    assert {expected for _, expected, _ in accuracy(quiet, TODAY).days} == {20}
    assert accuracy(quiet, TODAY).percent == 4  # 20 of 500


def test_accuracy_leaves_out_closed_days_and_stops_at_0(quiet):
    every_day(quiet, 28, lambda day: 2 if day >= ago(7) else 20)
    for sale in quiet.query(model.DailySale).where(model.DailySale.sold_on == ago(3)):
        quiet.delete(sale)
    close_day(quiet, ago(3), "Snow")
    assert len(accuracy(quiet, TODAY).days) == 6 and accuracy(quiet, TODAY).percent == 0


def test_trained_on(quiet):
    every_day(quiet, 21)
    assert trained_on(quiet, TODAY) == (21, date(2026, 12, 2), date(2026, 12, 22))
    assert show_span(date(2026, 9, 1), date(2026, 12, 21)) == "Sep 1 – Dec 21"
    assert show_span(date(2025, 9, 1), date(2026, 12, 21)) == "Sep 1, 2025 – Dec 21, 2026"
