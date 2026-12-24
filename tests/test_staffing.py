from datetime import timedelta

import pytest

from conftest import MANAGER, TODAY, add_sales, add_shift
from fme.events import close_day
from fme.shop import Problem
from fme.staffing import set_rule, suggestions

SUNDAY = TODAY + timedelta(days=4)


@pytest.fixture
def busy_sunday(quiet):
    """154 pies expected, with one person on the oven and one driver."""
    for weeks in range(1, 5):
        add_sales(quiet, SUNDAY - timedelta(weeks=weeks), large_cheese=154)
    set_rule(quiet, "oven", 1, 130)
    set_rule(quiet, "driver", 1, 60)
    set_rule(quiet, "cashier", 1, None)
    add_shift(quiet, "Dee", SUNDAY, "14:00", "22:00")
    add_shift(quiet, "Marcus", SUNDAY, "16:00", "20:00")
    add_shift(quiet, "Marcus", SUNDAY, "20:30", "22:00")  # still one person
    add_shift(quiet, "Priya", SUNDAY, "12:00", "16:00")
    return quiet


def extra(session):
    return {day: {each.job: each.extra for each in short}
            for day, (_, short) in suggestions(session, [SUNDAY], TODAY).items()}


def test_one_more_on_the_oven_and_two_more_drivers(busy_sunday):
    assert extra(busy_sunday) == {SUNDAY: {"oven": 1, "driver": 2}}


def test_an_open_shift_counts_as_planned(busy_sunday):
    add_shift(busy_sunday, None, SUNDAY, "14:00", "22:00", job="oven")
    assert extra(busy_sunday) == {SUNDAY: {"driver": 2}}


def test_nothing_on_a_closed_day_or_without_rules(busy_sunday):
    for job in ("oven", "driver", "cashier"):
        set_rule(busy_sunday, job, None, None)
    assert extra(busy_sunday) == {}
    set_rule(busy_sunday, "oven", 5, None)
    close_day(busy_sunday, SUNDAY, "Closed")
    assert extra(busy_sunday) == {}
    with pytest.raises(Problem):
        set_rule(busy_sunday, "oven", 1, 0)


def test_the_schedule_suggests_and_fills_in_the_job(log_in, busy_sunday, nine_am):
    busy_sunday.commit()
    maria = log_in(MANAGER)
    page = maria.get(f"/schedule?week={SUNDAY}").text
    assert "about 154 pies" in page and "+2 Delivery" in page
    assert 'value="driver" selected' in maria.get(f"/schedule/shifts/new?day={SUNDAY}&job=driver").text
    assert maria.post("/schedule/staffing", data={"minimum_oven": "4", "pies_oven": ""}).status_code == 302
    page = maria.get(f"/schedule?week={SUNDAY}").text
    assert "+3 Oven" in page and "Delivery<span" not in page
