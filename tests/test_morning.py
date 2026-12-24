"""One test per check in the Morning Check, a whole known brief, and proof that it changes nothing else."""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from conftest import TODAY, add_count, add_sales, add_shift, messages, named, staff
from fme.complaints import log_complaint
from fme.db import shop_session
from fme.events import add_event, close_day
from fme.goals import set_goal
from fme.models import Base, Bill, Deal, DoughBatch, MorningBrief, Notification, ShopOwned, Supplier
from fme.morning import checks, compare, run_morning_check
from fme.requests import ask_time_off, call_in_sick
from fme.staffing import set_rule

YESTERDAY, FRIDAY = TODAY - timedelta(days=1), TODAY + timedelta(days=2)
NOW = datetime(2026, 12, 23, 14, 0)

pytestmark = pytest.mark.usefixtures("nine_am")


def lines(session, key):
    """'title text' of the lines whose key starts with `key`."""
    return [f"{entry['title']} {entry['text']}".strip() for entry in checks(session, TODAY)
            if entry["key"].startswith(key)]


def test_new_complaints_and_repeats(quiet):
    maria = staff(quiet, "Maria").user_id
    for hour, kind, channel in ((20, "cold", "delivery_app"), (21, "wrong_order", "phone"), (22, "cold", "delivery_app")):
        log_complaint(quiet, maria, kind, channel, datetime(2026, 12, 22, hour))
    assert lines(quiet, "complaints") == [
        "3 complaints yesterday: cold pizza (delivery app), wrong order (phone), cold pizza (delivery app).",
        '2 "cold pizza" complaints this week, all delivery app after 8 PM.']


def test_call_outs_and_requests(quiet):
    shift = add_shift(quiet, "Dee", TODAY, "14:00", "22:00")
    call_in_sick(quiet, staff(quiet, "Dee"), shift, "Private reason", NOW)
    ask_time_off(quiet, staff(quiet, "Jo"), FRIDAY, FRIDAY, "Trip", TODAY)
    [call] = lines(quiet, "call-out")
    assert call.startswith("Dee Carter called in sick. Wed, Dec 23, 2 PM – 10 PM (Oven). ")
    assert call.endswith("available covers.") and "Private" not in str(checks(quiet, TODAY))
    assert lines(quiet, "requests") == ["2 staff requests waiting. 1 is a sick call."]


def test_old_dough(quiet):
    quiet.add_all(DoughBatch(made_on=TODAY - timedelta(days=age), size="large", balls=20, balls_left=left)
                  for age, left in ((3, 12), (5, 4), (1, 9)))
    quiet.flush()
    assert lines(quiet, "dough-") == ["4 dough balls are past 3 days. Toss them, or mark them used.",
                                      "12 dough balls expire today. Use them first today."]


def four_weeks(session, **pies):
    for days in range(1, 29):
        add_sales(session, TODAY - timedelta(days=days), **pies)


def test_low_stock_and_tonights_dough(quiet):
    four_weeks(quiet, large_cheese=20)
    add_count(quiet, YESTERDAY, "Mozzarella", 22)
    add_count(quiet, YESTERDAY, "High-gluten flour", 10)
    assert lines(quiet, "stock") == ["Mozzarella is short for Friday. 22 lb on hand, 45 lb needed.",
                                     "Flour is short for tonight's dough. 10 lb on hand, 17 lb needed."]
    assert lines(quiet, "dough") == ["Make 20 large dough balls tonight for Friday."]


def test_closed_days_and_events(quiet):
    four_weeks(quiet, large_cheese=20)
    close_day(quiet, FRIDAY, "Christmas Day")
    add_event(quiet, "game", "Bills vs. Jets", TODAY + timedelta(days=4))
    assert lines(quiet, "dough") == ["No dough to make tonight. You're closed Friday (Christmas Day)."]
    assert lines(quiet, "day") == ["You're closed Friday: Christmas Day."]
    assert "Bills vs. Jets (Sunday) isn't in the forecast. No past sales like it to learn from." in lines(
        quiet, "not-counted")


def test_a_learned_game_day(quiet):
    games = [TODAY - timedelta(days=days) for days in (10, 24, 38, 52)]
    for days in range(1, 85):
        day = TODAY - timedelta(days=days)
        add_sales(quiet, day, large_cheese=150 if day in games else 100)
    for day in [*games, TODAY + timedelta(days=4)]:
        add_event(quiet, "game", "Bills vs. Jets", day)
    assert lines(quiet, "day") == ["Sunday: +50% large pies: Bills vs. Jets. About 150 pies expected."]


def test_staffing(quiet):
    four_weeks(quiet, large_cheese=100)
    set_rule(quiet, "driver", 1, 60)
    for days in range(3):
        add_shift(quiet, "Marcus", TODAY + timedelta(days=days), "16:00", "22:00")
    assert lines(quiet, "staff") == ["You may need more people: Wed +1 delivery; Thu +1 delivery; Fri +1 delivery."]


def test_schedule_warnings(quiet):
    for days in range(5):
        add_shift(quiet, "Sam", TODAY + timedelta(days=days - 2), "08:00", "16:30", rest=30)
    assert lines(quiet, "rules") == []  # exactly 40 hours
    add_shift(quiet, "Sam", TODAY + timedelta(days=3), "08:00", "10:00")
    [warning] = lines(quiet, "rules")
    assert "this week. Sam Rivera: overtime, 42 hours" in warning


def test_bills(quiet):
    supplier = named(quiet, Supplier, "Lakeside Foods").id
    for due, paid in ((-1, None), (2, None), (8, None), (3, TODAY)):
        quiet.add(Bill(supplier_id=supplier, total_cents=61200, billed_on=YESTERDAY,
                       due_on=TODAY + timedelta(days=due), paid_on=paid))
    quiet.flush()
    assert lines(quiet, "bill") == ["Lakeside Foods bill $612.00 was due Tue, Dec 22.",
                                    "Lakeside Foods bill $612.00 is due Fri, Dec 25."]


def test_live_and_ending_deals(quiet):
    for title, status, days in (("Soon", "live", 2), ("Later", "live", 20), ("Draft", "draft", 2)):
        quiet.add(Deal(title=title, items=[], price_cents=1, weekdays=[0], status=status, starts_on=TODAY,
                       ends_on=TODAY + timedelta(days=days)))
    quiet.flush()
    assert lines(quiet, "deal") == ['"Soon" ends Friday.', '"Later" ends Tue, Jan 12.']


def test_no_sales_yesterday(quiet):
    assert lines(quiet, "no-sales")[0].startswith("No sales entered for yesterday.")
    add_sales(quiet, YESTERDAY, large_cheese=0)  # entered, even if none were sold
    assert lines(quiet, "no-sales") == []


def test_no_sales_expected_when_closed_yesterday(quiet):
    close_day(quiet, YESTERDAY, "Closed")
    assert lines(quiet, "no-sales") == []


@pytest.mark.parametrize("days, says", [
    (None, "No inventory count yet."), (2, None), (3, "No inventory count since Sunday."),
    (7, "No inventory count since Wed, Dec 16.")])
def test_no_inventory_count_since(quiet, days, says):
    if days is not None:
        add_count(quiet, TODAY - timedelta(days=days), "Mozzarella", 500)
    found = lines(quiet, "no-count")
    assert found[0].startswith(says) if says else found == []


def test_goals_hit_and_missed(quiet):
    add_sales(quiet, YESTERDAY, large_cheese=100)
    set_goal(quiet, "sales", "day", Decimal(1500))
    set_goal(quiet, "food_cost_pct", "day", Decimal(18))
    assert lines(quiet, "goals") == ["Yesterday: sales $1,799 (goal $1,500 ✓), food cost 18.6% (goal 18% ✗)."]


def test_a_whole_known_brief(quiet):
    """Seeded recipes, 28 plain days, one short ingredient and one bill."""
    four_weeks(quiet, large_cheese=20)
    add_count(quiet, YESTERDAY, "Mozzarella", 22)
    quiet.add(Bill(supplier_id=named(quiet, Supplier, "Lakeside Foods").id, total_cents=61200, billed_on=YESTERDAY,
                   due_on=FRIDAY))
    quiet.flush()
    brief = run_morning_check(quiet, TODAY)
    assert [f"{entry['title']} {entry['text']}".strip() for entry in brief.lines] == [
        "Mozzarella is short for Friday. 22 lb on hand, 45 lb needed.",
        "Lakeside Foods bill $612.00 is due Fri, Dec 25.",
        "Make 20 large dough balls tonight for Friday.",
        "Christmas Eve (Thursday) isn't in the forecast. No past sales like it to learn from.",
        "Christmas Day (Friday) isn't in the forecast. No past sales like it to learn from."]
    assert messages(quiet, "Maria") == ["Your morning brief is ready: 5 things to know, 1 urgent."]


def rows(session):
    """Every row in the shop, by table."""
    return {mapper.class_.__name__: [tuple(row) for row in session.execute(
                select(*(getattr(mapper.class_, column.key) for column in mapper.column_attrs)).order_by(mapper.class_.id))]
            for mapper in Base.registry.mappers if issubclass(mapper.class_, ShopOwned)}


def test_it_only_writes_the_brief_and_one_notification(engine, pizzo):
    with shop_session(engine, pizzo) as session:
        before = rows(session)
        run_morning_check(session, TODAY)
        run_morning_check(session, TODAY)  # once a day
        session.commit()
        after = rows(session)
    changed = {name for name in before if before[name] != after[name]}
    assert changed == {MorningBrief.__name__, Notification.__name__}
    assert len(after["MorningBrief"]) == 1 and len(after["Notification"]) == len(before["Notification"]) + 1


def test_what_changed_since_the_check():
    saved = [{"key": "a", "title": "old"}, {"key": "b", "title": "b"}]
    now = [{"key": "a", "title": "now"}, {"key": "c", "title": "c"}]
    assert [(entry["title"], entry["state"]) for entry in compare(saved, now)] == [("c", "new"), ("now", ""), ("b", "done")]
