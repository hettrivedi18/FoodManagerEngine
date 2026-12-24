from datetime import date, timedelta
from decimal import Decimal

import pytest

from conftest import TODAY, add_count, add_sales, two_sizes
from fme.dough import days_covered, dough_plan, flour_needed, freshness, log_batch, set_left, toss
from fme.events import close_day
from fme.inventory import find_ingredient, on_hand, packs_to_order
from fme.models import DoughBatch
from fme.shop import Problem

OUNCES = {"large": Decimal(22), "medium": Decimal(13)}


def usual_friday(session):
    """84 large and 40 medium on each of the last 4 Fridays."""
    for weeks in range(1, 5):
        add_sales(session, TODAY + timedelta(days=2) - timedelta(weeks=weeks), large_cheese=44, large_pepperoni=40,
                  medium_cheese=25, medium_pepperoni=15)


def test_flour_for_84_large_and_40_medium():
    assert flour_needed({"large": 84, "medium": 40}, OUNCES) == Decimal("88.8")


@pytest.mark.parametrize("need, have, packs", [
    ("88.8", "61", 1), ("88.8", "38.8", 1), ("88.8", "38.7", 2), ("88.8", "88.8", 0), ("88.8", "200", 0)])
def test_whole_bags(need, have, packs):
    assert packs_to_order(Decimal(need), Decimal(have), Decimal(50)) == packs


def test_the_plans_example(quiet):
    usual_friday(quiet)
    add_count(quiet, TODAY - timedelta(days=1), "High-gluten flour", 61)
    plan = dough_plan(quiet, TODAY)
    assert plan.for_day == TODAY + timedelta(days=2)
    assert two_sizes(plan.to_make) == {"large": 84, "medium": 40}
    assert (plan.need_lb, plan.have_lb, plan.short_lb, plan.packs) == (89, 61, 28, 1)


def test_dough_already_made_tonight_leaves_the_rest(quiet):
    usual_friday(quiet)
    add_count(quiet, TODAY - timedelta(days=1), "High-gluten flour", 100)
    log_batch(quiet, TODAY, "large", 84)  # takes 69.3 lb of flour
    plan = dough_plan(quiet, TODAY)
    assert two_sizes(plan.to_make) == {"large": 0, "medium": 40}
    assert plan.flour_need == Decimal("19.5")
    assert on_hand(quiet, find_ingredient(quiet, "High-gluten flour"), TODAY).quantity == Decimal("30.7")
    assert (plan.short_lb, plan.packs) == (0, 0)


def test_uncounted_flour_is_not_called_short(quiet):
    usual_friday(quiet)
    plan = dough_plan(quiet, TODAY)
    assert plan.flour_have is None and plan.packs == 0


@pytest.mark.parametrize("day, state", [
    (date(2026, 12, 23), "ok"), (date(2026, 12, 24), "today"), (date(2026, 12, 25), "old")])
def test_mondays_dough_is_due_thursday(day, state):
    assert freshness(DoughBatch(made_on=date(2026, 12, 21)), day) == state


def test_use_and_toss():
    batch = DoughBatch(made_on=TODAY, size="large", balls=84, balls_left=84, balls_tossed=0)
    set_left(batch, 12)
    for wrong in (13, -1):
        with pytest.raises(Problem):
            set_left(batch, wrong)
    toss(batch, TODAY)
    assert (batch.balls_left, batch.balls_tossed, batch.tossed_on) == (0, 12, TODAY)
    with pytest.raises(Problem):
        toss(batch, TODAY)


WEDNESDAY, THURSDAY, FRIDAY, SATURDAY, SUNDAY = (date(2026, 12, day) for day in (23, 24, 25, 26, 27))
MONDAY = date(2026, 12, 28)


@pytest.mark.parametrize("closed, night, covers", [
    ([], WEDNESDAY, [FRIDAY]),
    ([FRIDAY], WEDNESDAY, []),                    # closed on Christmas: nothing to make
    ([FRIDAY], THURSDAY, [SATURDAY, SUNDAY]),     # nobody is in on Friday to make Sunday's
    ([FRIDAY], FRIDAY, []),
    ([FRIDAY], SATURDAY, [MONDAY]),
    ([THURSDAY, FRIDAY], SATURDAY, [SUNDAY, MONDAY]),  # Wednesday would be 4 days before Sunday
])
def test_which_days_a_night_covers(closed, night, covers):
    assert days_covered(closed, night) == covers


def test_no_dough_plan_for_christmas(quiet):
    usual_friday(quiet)
    close_day(quiet, FRIDAY, "Christmas Day")
    plan = dough_plan(quiet, WEDNESDAY)
    assert plan.closed == "closed Friday (Christmas Day)"
    assert two_sizes(plan.to_make) == {"large": 0, "medium": 0} and plan.packs == 0


def test_christmas_eve_makes_two_days_of_dough(quiet):
    close_day(quiet, FRIDAY, "Christmas Day")
    for weeks in range(1, 4):
        add_sales(quiet, SATURDAY - timedelta(weeks=weeks), large_cheese=50)
        add_sales(quiet, SUNDAY - timedelta(weeks=weeks), large_cheese=34)
    plan = dough_plan(quiet, THURSDAY)
    assert plan.day_names == "Saturday and Sunday" and plan.to_make["large"] == 84
    assert plan.need_lb == 70  # 84 x 22 oz x 60% = 69.3 lb
