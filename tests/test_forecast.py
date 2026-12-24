from datetime import timedelta
from decimal import Decimal

import pytest

import fme.forecast as model
from conftest import MANAGER, TODAY, add_sales, named, two_sizes
from fme.events import add_event, close_day
from fme.forecast import Choice, History, backtest, best, fit, forecast, latest_tests, learning, periods_to_test, pick_scores, picks, retrain
from fme.models import Deal, MenuItem
from fme.web.forms import FILTERS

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


# ---------- Choosing a method ----------

def results_of(session):
    """{choice: Backtest}"""
    return {test.choice: test for test in backtest(History(session, TODAY, TODAY))}


WEEKDAY, LINEAR, BOOSTING = Choice("weekday"), Choice("linear"), Choice("boosting")


def test_misses_by_hand(quiet):
    """Two larges and a medium, always 20, 20 and 10 until the last 28 days: then 23, 18 and 14."""
    for n in range(1, 71):
        late = n <= 28
        add_sales(quiet, ago(n), large_cheese=23 if late else 20, large_pepperoni=18 if late else 20,
                  medium_cheese=14 if late else 10)
    test = results_of(quiet)[WEEKDAY]
    assert test.periods == 1
    assert test.item_mae == 3               # (3 + 2 + 4) / 3
    assert test.size_mae == Decimal("2.5")  # large: 41 - 40 = 1, medium: 4
    assert test.shop_mae == 5               # 55 - 50


@pytest.mark.parametrize("days, periods, learned_from", [
    (28, 0, None), (29, 1, 1), (69, 1, 41), (70, 1, 42), (98, 2, 42), (154, 4, 42), (300, 4, 188)])
def test_periods_need_6_weeks_before_them_or_fall_back_to_one(quiet, days, periods, learned_from):
    weekly(quiet, days)
    found = periods_to_test(History(quiet, TODAY, TODAY))
    assert len(found) == periods
    if found:
        past, tested = found[-1]
        assert len(past.total.days) == learned_from and len(tested) == 28


def test_a_period_never_learns_from_its_own_days(quiet, monkeypatch):
    weekly(quiet, 98)
    learned = []
    monkeypatch.setattr(model, "fit", lambda method, rows, pies: learned.append((method, pies)) or fit(method, rows, pies))
    model.predict_once.cache_clear()
    found = periods_to_test(History(quiet, TODAY, TODAY))
    for past, tested in found:
        assert past.total.days[-1] < past.today == tested[0]
    backtest(History(quiet, TODAY, TODAY))
    assert {len(pies) for _, pies in learned} == {42, 70}  # the sales before each period, never all 98


def test_a_tie_goes_to_the_simpler_method(quiet):
    weekly(quiet, 98, pies=lambda day: 20)
    tests = backtest(History(quiet, TODAY, TODAY))
    assert {test.size_mae for test in tests} == {0} and best(tests) == WEEKDAY
    assert best([]) == WEEKDAY


def test_each_method_can_win(quiet):
    weekly(quiet, 98, games=[ago(n) for n in (3, 10, 24, 38, 45, 52, 66, 73, 80, 94)])
    found = results_of(quiet)
    assert best(list(found.values())) == BOOSTING  # only boosting knows about games
    assert found[BOOSTING].size_mae < found[WEEKDAY].size_mae < found[LINEAR].size_mae


def test_linear_wins_when_single_weekdays_are_noise(quiet):
    """Fridays were high for 6 weeks by chance, and then weren't."""
    weekly(quiet, 70, pies=lambda day: 40 if day.weekday() >= 5 else 27 if day.weekday() == 4 and day < ago(28)
           else 18 if day.weekday() < 4 and day < ago(28) else 20)
    assert best(backtest(History(quiet, TODAY, TODAY))) == LINEAR


@pytest.mark.parametrize("choice, fridays", [(WEEKDAY, 50), (LINEAR, 30), (BOOSTING, 50)])
def test_the_shops_choice_is_saved_and_used(quiet, monkeypatch, choice, fridays):
    weekly(quiet, 98)
    monkeypatch.setattr(model, "best", lambda _: choice)
    retrain(quiet, TODAY)
    retrain(quiet, TODAY)  # the same night again replaces, not duplicates
    monkeypatch.setattr(model, "best", None)  # from here on, the saved choice is read
    tests = latest_tests(quiet)
    assert [test.method for test in tests] == ["weekday", "linear", "boosting"]
    assert [test.method for test in tests if test.used] == [choice.method]
    assert tests[0].size_mae == 0 and tests[0].periods == 2
    assert on(quiet, FRIDAY).sizes["large"] == fridays


def test_the_pick_by_hand(quiet):
    """20 every day until 28 days ago, then weekends sell 34 and other days 20.

    Each period starts knowing only 20s. All methods tie, so the pick is the weekday average. It misses by 14
    on the 8 weekend days of the last 28, and by 0 on the other 76 days.
    """
    weekly(quiet, 126, pies=lambda day: 34 if day >= ago(28) and day.weekday() >= 5 else 20)
    history = History(quiet, TODAY, TODAY)
    assert picks(periods_to_test(history)) == [WEEKDAY] * 3
    assert pick_scores(history) == (Decimal(14 * 8) / 84,) * 3


def test_the_pick_never_uses_later_sales(quiet):
    """Changing every sale in the newest period doesn't change what was picked for it."""
    weekly(quiet, 126)
    before = [picks(periods_to_test(History(quiet, TODAY, TODAY)))[0]]
    for sale in quiet.scalars(model.select(model.DailySale).where(model.DailySale.sold_on >= ago(28))):
        sale.quantity = 500
    quiet.flush()
    assert [picks(periods_to_test(History(quiet, TODAY, TODAY)))[0]] == before


def test_a_shop_that_was_still_learning_is_scored_on_its_weekday_average(quiet):
    weekly(quiet, 60)  # 32 days before the only period: under 6 weeks
    assert picks(periods_to_test(History(quiet, TODAY, TODAY))) == [WEEKDAY]


def test_the_pick_and_every_method_are_scored_on_the_same_pies_and_days(engine, pizzo, monkeypatch):
    from fme.db import shop_session
    scored, expect = [], History.expect

    def watch(self, item, day, without=(), choice=None):
        scored.append((self.today, day, item.recipe.size, item.id))
        return expect(self, item, day, without, choice)
    with shop_session(engine, pizzo) as session:
        history = History(session, TODAY, TODAY)
        periods = periods_to_test(history)
        chosen = picks(periods)
        monkeypatch.setattr(History, "expect", watch)
        found = []
        for choices in (chosen, *([choice] * len(periods) for choice in (WEEKDAY, LINEAR, BOOSTING))):
            scored.clear()
            model.score(history, periods, choices)
            found.append(list(scored))
    assert len(periods) == 3 and len(found[0]) == 3 * 28 * 4  # days, pies
    assert len({key[:3] for key in found[0]}) == 3 * 28 * 2   # days, sizes
    assert all(each == found[0] for each in found)


def test_the_picks_row_is_hidden_without_a_score(quiet, log_in, nine_am):
    weekly(quiet, 98)
    retrain(quiet, TODAY)
    quiet.commit()
    maria = log_in(MANAGER)
    for path in ("/dough", "/forecast/week"):
        page = maria.get(path).text
        assert "The app's pick at the time" in page and "In hindsight: one method for every period" in page
    for test in latest_tests(quiet):  # saved before migration 0011
        test.pick_item_mae = test.pick_size_mae = test.pick_shop_mae = None
    quiet.commit()
    page = maria.get("/forecast/week").text
    assert "Weekday average" in page and "pick at the time" not in page and "For real" not in page


def test_a_new_pie_in_an_old_shop_uses_its_weekday_average(quiet, monkeypatch):
    monkeypatch.setattr(model, "best", lambda _: LINEAR)
    weekly(quiet, 98)
    for n in range(1, 15):
        add_sales(quiet, ago(n), medium_cheese=9 if ago(n).weekday() == 4 else 5)
    result = on(quiet, FRIDAY)
    assert two_sizes(result.sizes) == {"large": 30, "medium": 9}


# ---------- Top-down ----------

def small_sellers(session, days=98):
    """Large cheese sells 10 to 70. Two mediums sell 3 and 1 on every day."""
    weekly(session, days)
    for n in range(1, days + 1):
        add_sales(session, ago(n), medium_cheese=3, medium_pepperoni=1)


def test_small_sellers_get_their_share_of_the_total(quiet, monkeypatch):
    monkeypatch.setattr(model, "best", lambda _: Choice("weekday", top_down=True))
    small_sellers(quiet)
    history = History(quiet, TODAY, FRIDAY)
    big, three, one = (named(quiet, MenuItem, name) for name in ("Large cheese", "Medium cheese", "Medium pepperoni"))
    # 28 days: 4 weeks of 280 large, 84 and 28 mediums, 1232 in all
    assert history.shares == {three.id: Decimal(84) / 1232, one.id: Decimal(28) / 1232}
    pies = on(quiet, FRIDAY).pies
    assert pies[big] == 50  # sells too many for a share
    assert pies[three] == 54 * Decimal(84) / 1232 and pies[one] == 54 * Decimal(28) / 1232
    assert sum(history.shares.values()) * 54 == pies[three] + pies[one]


def test_top_down_is_only_tested_with_small_sellers(quiet):
    weekly(quiet, 98)
    assert not any(choice.top_down for choice in results_of(quiet))
    for n in range(1, 99):
        add_sales(quiet, ago(n), medium_cheese=3)
    assert sum(choice.top_down for choice in results_of(quiet)) == 3


def test_top_down_wins_when_a_small_seller_recently_caught_on(quiet):
    """Shares come from the last 28 days, while a weekday average still remembers the slow months."""
    for n in range(1, 155):
        add_sales(quiet, ago(n), large_cheese=40, medium_cheese=4 if n <= 56 else 1)
    found = results_of(quiet)
    top_down = found[Choice("weekday", top_down=True)]
    assert top_down.size_mae < found[WEEKDAY].size_mae
    assert best([found[WEEKDAY], top_down]) == top_down.choice


def test_a_deal_does_not_lift_other_small_sellers(quiet, monkeypatch):
    monkeypatch.setattr(model, "best", lambda _: Choice("weekday", top_down=True))
    small_sellers(quiet)
    pie = named(quiet, MenuItem, "Medium cheese")
    before = on(quiet, FRIDAY).pies
    quiet.add(Deal(title="Deal", items=[{"menu_item_id": pie.id, "quantity": 1}], price_cents=1, weekdays=[4],
                   status="live", starts_on=FRIDAY, ends_on=FRIDAY))
    quiet.flush()
    after = on(quiet, FRIDAY).pies
    other = named(quiet, MenuItem, "Medium pepperoni")
    assert after[pie] == 3 and after[other] == before[other]


def test_an_event_reaches_small_sellers_through_the_total(quiet, monkeypatch):
    monkeypatch.setattr(model, "best", lambda _: Choice("boosting", top_down=True))
    games = [ago(n) for n in (10, 24, 38, 45, 52)]
    weekly(quiet, 98, games=games)
    for n in range(1, 99):
        add_sales(quiet, ago(n), medium_cheese=6 if ago(n) in games else 3)
    add_event(quiet, "game", "Bills vs. Jets", SUNDAY)
    result = on(quiet, SUNDAY)
    assert result.why[0].startswith("+") and "Bills vs. Jets" in result.why[0] and not result.not_counted
    assert result.sizes["medium"] > 3


def test_another_shops_sales_never_count(engine, quiet, other_shop):
    from fme.db import shop_session
    weekly(quiet, 98)
    retrain(quiet, TODAY)
    quiet.commit()
    with shop_session(engine, other_shop[0]) as session:
        assert latest_tests(session) == [] and not History(session, TODAY, TODAY).total.days
        retrain(session, TODAY)
        assert latest_tests(session) == []


def test_number2_rounds_half_up_without_a_dollar_sign():
    assert [FILTERS["number2"](Decimal(value)) for value in ("5.045", "0", "1234.5")] == ["5.05", "0.00", "1,234.50"]


def test_the_pages_show_what_is_used(quiet, log_in, nine_am):
    weekly(quiet, 98)
    retrain(quiet, TODAY)
    quiet.commit()
    for path in ("/dough", "/forecast/week"):
        page = log_in(MANAGER).get(path).text
        assert "2 periods of 28 days" in page and page.count("✓ Used") == 1 and "Gradient boosting" in page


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


def test_seeded_sales_boosting_beats_the_others(engine, pizzo):
    from fme.db import shop_session
    with shop_session(engine, pizzo) as session:
        retrain(session, TODAY)
        misses = {test.method: test.size_mae for test in latest_tests(session)}
        assert misses["boosting"] < misses["weekday"] < misses["linear"]
        assert [test.method for test in latest_tests(session) if test.used] == ["boosting"]
