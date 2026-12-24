from datetime import timedelta
from decimal import Decimal

from conftest import TODAY, add_sales, named
from fme.forecast import forecast
from fme.models import Deal, Event, MenuItem

FRIDAY = TODAY + timedelta(days=2)


def weeks_before(day, weeks):
    return day - timedelta(weeks=weeks)


def test_average_of_the_last_four_same_weekdays(quiet):
    for weeks, pies in enumerate([80, 82, 86, 88, 500], start=1):  # the 5th week back is ignored
        add_sales(quiet, weeks_before(FRIDAY, weeks), large_cheese=pies)
        add_sales(quiet, weeks_before(FRIDAY, weeks) - timedelta(days=1), large_cheese=7)  # Thursdays
    result = forecast(quiet, [FRIDAY], TODAY)[FRIDAY]
    assert result.pies == {named(quiet, MenuItem, "Large cheese"): Decimal(84)}
    assert result.sizes == {"large": 84, "medium": 0}
    assert result.missing == ["Large pepperoni", "Medium cheese", "Medium pepperoni"]


def test_event_and_deal_days_are_skipped(quiet):
    for weeks, pies in enumerate([300, 80, 400, 82, 86, 88], start=1):
        add_sales(quiet, weeks_before(FRIDAY, weeks), large_cheese=pies)
    quiet.add(Event(name="Game", kind="game", event_date=weeks_before(FRIDAY, 1)))
    quiet.add(Deal(title="Deal", items=[], price_cents=1, weekdays=[4], status="ended",
                   starts_on=weeks_before(FRIDAY, 3), ends_on=weeks_before(FRIDAY, 3)))
    quiet.flush()
    assert forecast(quiet, [FRIDAY], TODAY)[FRIDAY].sizes["large"] == 84


def test_three_weeks_or_very_old_sales_are_too_little(quiet):
    for weeks in (1, 2, 3, 12):
        add_sales(quiet, weeks_before(FRIDAY, weeks), large_cheese=80)
    result = forecast(quiet, [FRIDAY], TODAY)[FRIDAY]
    assert result.pies == {} and "Large cheese" in result.missing


def test_sizes_round_up_once(quiet):
    for weeks, pies in enumerate([1, 1, 1, 2], start=1):  # 1.25 each, 2.5 together
        add_sales(quiet, weeks_before(FRIDAY, weeks), large_cheese=pies, large_pepperoni=pies)
    assert forecast(quiet, [FRIDAY], TODAY)[FRIDAY].sizes["large"] == 3
