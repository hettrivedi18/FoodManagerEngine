from datetime import timedelta
from decimal import Decimal

import pytest

import fme.forecast as model
from conftest import MANAGER, TODAY, add_sales, named, two_sizes
from fme.events import add_event, close_day
from fme.forecast import compare, fit, forecast, latest_runs, learning, retrain
from fme.models import Deal, MenuItem

FRIDAY = TODAY + timedelta(days=2)
SUNDAY = TODAY + timedelta(days=4)


def ago(days):
    return TODAY - timedelta(days=days)


def weekly(session, days, games=(), pies=lambda day: 10 * (day.weekday() + 1)):
    """Large cheese: 10 on Mondays up to 70 on Sundays, doubled on game days."""
    for n in range(1, days + 1):
        add_sales(session, ago(n), large_cheese=pies(ago(n)) * (2 if ago(n) in games else 1))
    for day in games:
        add_event(session, "game", f"Bills {day}", day)


def on(session, day):
    return forecast(session, [day], TODAY)[day]


def cheese(session):
    return named(session, MenuItem, "Large cheese")


def test_under_6_weeks_it_averages_the_weekday(quiet):
    for weeks, pies in enumerate([80, 82, 86, 88], start=1):
        add_sales(quiet, FRIDAY - timedelta(weeks=weeks), large_cheese=pies)
        add_sales(quiet, FRIDAY - timedelta(weeks=weeks, days=1), large_cheese=7)
    result = on(quiet, FRIDAY)
    assert result.pies == {cheese(quiet): Decimal(84)}
    assert two_sizes(result.sizes) == {"large": 84, "medium": 0}
    assert result.missing == ["Large pepperoni", "Medium cheese", "Medium pepperoni"]


def test_the_weekday_average_leaves_out_events_and_deals(quiet):
    for weeks, pies in enumerate([300, 80, 400, 88], start=1):
        add_sales(quiet, FRIDAY - timedelta(weeks=weeks), large_cheese=pies)
    add_event(quiet, "custom", "Street fair", FRIDAY - timedelta(weeks=1))
    quiet.add(Deal(title="Deal", items=[{"menu_item_id": cheese(quiet).id, "quantity": 1}], price_cents=1,
                   weekdays=[4], status="ended", starts_on=FRIDAY - timedelta(weeks=3),
                   ends_on=FRIDAY - timedelta(weeks=3)))
    quiet.flush()
    assert on(quiet, FRIDAY).sizes["large"] == 84


@pytest.mark.parametrize("days, weeks", [(0, 0), (6, 0), (7, 1), (27, 3), (41, 5), (42, None), (80, None)])
def test_learning_x_of_6_weeks(quiet, days, weeks):
    weekly(quiet, days)
    assert learning(quiet, TODAY) == weeks


def test_an_old_sale_is_not_6_weeks_of_data(quiet):
    add_sales(quiet, ago(300), large_cheese=5)
    weekly(quiet, 21)
    assert learning(quiet, TODAY) == 4


def test_pages_say_learning(quiet, log_in, nine_am):
    weekly(quiet, 24)
    quiet.commit()
    maria = log_in(MANAGER)
    assert "Learning: 3 of 6 weeks" in maria.get("/dough").text
    assert "Learning: 3 of 6 weeks" in maria.get("/today").text


# ---------- The two models ----------

def rows(days):
    """No events: just the weekday and the deal flag, starting on a Monday."""
    return tuple((n % 7, False) for n in range(days))


def test_average_miss_by_hand():
    before = tuple(20 if weekday >= 5 else 10 for weekday, _ in rows(28))
    after = (12, 12, 12, 12, 12, 20, 20)  # off by 2 on five of seven days
    found = compare(rows(35), before + after, 28)
    assert found["linear"] == Decimal("1.43")
    assert found["boosting"] == Decimal("1.43")


def test_linear_misses_what_differs_between_weekdays():
    pies = tuple(10 * (weekday + 1) for weekday, _ in rows(84))
    found = compare(rows(84), pies, 56)
    # Weekdays 10 to 50 are all guessed as 30, weekends 60 and 70 as 65: (20+10+0+10+20+5+5) / 7
    assert found["linear"] == Decimal("10.00")
    assert found["boosting"] < Decimal("0.05")


def test_the_last_4_weeks_are_never_learned_from(quiet, monkeypatch):
    weekly(quiet, 84)
    learned = []
    monkeypatch.setattr(model, "fit", lambda method, rows, pies: learned.append(len(rows)) or fit(method, rows, pies))
    compare.cache_clear()
    history = model.History(quiet, TODAY, TODAY)
    each = history.item(cheese(quiet))
    assert learned == [56, 56] and each.days[55] == ago(29) and each.days[56] == ago(28)


@pytest.mark.parametrize("linear, boosting, used", [("1", "2", "linear"), ("2", "1", "boosting"), ("1", "1", "boosting")])
def test_the_model_that_misses_by_less_is_used_and_saved(quiet, monkeypatch, linear, boosting, used):
    weekly(quiet, 84)
    monkeypatch.setattr(model, "compare", lambda *_: {"linear": Decimal(linear), "boosting": Decimal(boosting)})
    retrain(quiet, TODAY)
    retrain(quiet, TODAY)  # the same night again replaces, not duplicates
    [(item, run)] = latest_runs(quiet)
    assert (item.name, run.method, run.days) == ("Large cheese", used, 84)
    assert (run.linear_mae, run.boosting_mae) == (Decimal(linear), Decimal(boosting))
    assert on(quiet, FRIDAY).sizes["large"] == (30 if used == "linear" else 50)  # Fridays sell 50


def test_a_game_day_and_why(quiet):
    weekly(quiet, 84, games=[ago(10), ago(24), ago(38), ago(45), ago(52)])  # Sunday, Dec 13 and four before
    add_event(quiet, "game", "Bills vs. Jets", SUNDAY)
    result = on(quiet, SUNDAY)
    assert 138 <= result.sizes["large"] <= 142  # 70, doubled
    assert result.why == ["+100% large pies: Bills vs. Jets", "Sundays run 75% above your average day"]
    assert result.event_why == result.why[:1] and result.not_counted == []


def test_an_event_never_seen_before_is_not_counted(quiet):
    weekly(quiet, 84)
    add_event(quiet, "super_bowl", "", SUNDAY)
    result = on(quiet, SUNDAY)
    assert result.not_counted == ["Super Bowl"] and result.sizes["large"] == 70 and not result.event_why


def test_no_number_on_a_closed_day_and_closed_days_are_not_zeros(quiet):
    weekly(quiet, 84, pies=lambda day: 20)
    for sale in quiet.query(model.DailySale).where(model.DailySale.sold_on == ago(5)):
        quiet.delete(sale)
    close_day(quiet, ago(5), "Burst pipe")
    close_day(quiet, FRIDAY, "Christmas Day")
    closed = on(quiet, FRIDAY)
    assert (closed.closed, closed.pies, closed.missing, closed.total) == ("Christmas Day", {}, [], 0)
    assert on(quiet, FRIDAY + timedelta(days=1)).sizes["large"] == 20


def test_sizes_round_up_once(quiet):
    for weeks, pies in enumerate([1, 1, 1, 2], start=1):  # 1.25 each, 2.5 together
        add_sales(quiet, FRIDAY - timedelta(weeks=weeks), large_cheese=pies, large_pepperoni=pies)
    assert on(quiet, FRIDAY).sizes["large"] == 3


def test_seeded_sales_boosting_beats_linear_for_every_pie(engine, pizzo):
    from fme.db import shop_session
    with shop_session(engine, pizzo) as session:
        retrain(session, TODAY)
        runs = latest_runs(session)
        assert len(runs) == 4
        assert all(run.boosting_mae < run.linear_mae and run.method == "boosting" for _, run in runs)
