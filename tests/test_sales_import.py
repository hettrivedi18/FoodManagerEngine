from datetime import date, timedelta

import pytest
from sqlalchemy import select

from conftest import TODAY, add_sales, named
from fme import sales_import
from fme.events import close_day, closed_between
from fme.models import AuditLog, DailySale, Deal, DealSale, ForecastBacktest, MenuItem, SalesUpload, User
from fme.shop import Problem

MONDAY = date(2026, 12, 7)
HEADER = "date,item,size,quantity\n"


def start(session, text):
    maria = session.scalar(select(User.id).where(User.role == "manager"))
    return sales_import.start(session, maria, (HEADER + text).encode(), TODAY)


def save(session, text, closed=()):
    upload = start(session, text)
    return sales_import.save(session, upload, closed, upload.user_id, TODAY)


def look(session, text):
    return sales_import.preview(session, start(session, text), TODAY)


def sold(session):
    """{(day, pie): pies}"""
    return {(sale.sold_on, session.get(MenuItem, sale.menu_item_id).name): sale.quantity
            for sale in session.scalars(select(DailySale))}


@pytest.mark.parametrize("line, message", [
    ("yesterday,Cheese,Large,3", "isn't a date"), ("2026-02-30,Cheese,Large,3", "isn't a date"),
    ("13/1/2026,Cheese,Large,3", "isn't a date"), ("2026-12-23,Cheese,Large,3", "isn't in the past"),
    ("12/24/2026,Cheese,Large,3", "isn't in the past"), ("2026-12-01,,Large,3", "item is empty"),
    ("2026-12-01,Cheese,Large,", "whole number"), ("2026-12-01,Cheese,Large,-3", "whole number"),
    ("2026-12-01,Cheese,Large,2.5", "whole number"), ("2026-12-01,Cheese,Large,many", "whole number"),
    ("2026-12-01,Cheese,Large,10001", "too many"), ("2026-12-01,Cheese", "whole number"),
])
def test_a_bad_row_is_named_by_line_and_blocks_the_whole_file(quiet, line, message):
    text = f"2026-12-07,Cheese,Large,5\n\n{line}\n"
    [(number, problem)] = look(quiet, text).errors
    assert number == 4 and message in problem
    with pytest.raises(Problem, match="Nothing was saved"):
        save(quiet, text)
    assert sold(quiet) == {}


@pytest.mark.parametrize("content, message", [
    (b"", "Choose a file"), (b"PK\x03\x04", "isn't a CSV"), (b"date,item,quantity\n", "Missing: size"),
    (HEADER.encode(), "no sales"), (b"a" * (2 * 1024 * 1024 + 1), "2 MB")])
def test_not_a_sales_file(quiet, content, message):
    with pytest.raises(Problem, match=message):
        sales_import.start(quiet, 1, content, TODAY)


def test_dates_columns_and_spreadsheet_marks():
    text = '\ufeffQuantity, Size ,DATE,Item\n"1,200",L,12/7/2026,Cheese\n3.0,,12/7/26,Cheese\n4,L,2026-12-07,Cheese\n'
    rows = sales_import.read(sales_import.decode(text.encode()), TODAY).rows
    assert [(row.day, row.name, row.quantity) for row in rows] == [
        (MONDAY, ("cheese", "l"), 1200), (MONDAY, ("cheese", ""), 3), (MONDAY, ("cheese", "l"), 4)]


def test_items_are_matched_to_the_menu(quiet):
    names = [("cheese", "large"), ("pepperoni pizza", "med"), ('16" cheese pie', ""), ("wings", ""), ("cheese", "")]
    ids = {name: named(quiet, MenuItem, name).id for name in ("Large cheese", "Medium pepperoni")}
    assert sales_import.suggest(quiet, names) == {
        names[0]: ids["Large cheese"], names[1]: ids["Medium pepperoni"], names[2]: ids["Large cheese"]}


def test_every_item_needs_an_answer_and_the_answers_are_remembered(quiet):
    text = "2026-12-07,Cheese,Large,5\n2026-12-07,Wings,,9\n"
    upload = start(quiet, text)
    assert sales_import.preview(quiet, upload, TODAY).unmatched == [("wings", "")]
    with pytest.raises(Problem, match="Match every item"):
        sales_import.save(quiet, upload, [], upload.user_id, TODAY)
    sales_import.set_matching(quiet, upload, {**sales_import.matching_of(upload), ("wings", ""): None})
    sales_import.save(quiet, upload, [], upload.user_id, TODAY)
    assert sold(quiet) == {(MONDAY, "Large cheese"): 5}
    assert upload.content is None and look(quiet, text).unmatched == []


def test_all_skipped_or_not_on_the_menu(quiet):
    upload = start(quiet, "2026-12-07,Wings,,9\n")
    sales_import.set_matching(quiet, upload, {("wings", ""): None})
    assert "nothing to save" in sales_import.preview(quiet, upload, TODAY).errors[0][1]
    with pytest.raises(Problem):
        sales_import.set_matching(quiet, upload, {("wings", ""): 9999})


def test_repeated_rows_add_up_and_a_missing_pie_is_0(quiet):
    save(quiet, "2026-12-07,Cheese,Large,5\n2026-12-07,cheese pizza,L,2\n"
                "2026-12-08,Cheese,Large,4\n2026-12-08,Pepperoni,Large,6\n2026-12-09,Cheese,Large,1\n")
    assert sold(quiet) == {
        (MONDAY, "Large cheese"): 7,  # pepperoni isn't in the file yet, so it isn't 0 here
        (date(2026, 12, 8), "Large cheese"): 4, (date(2026, 12, 8), "Large pepperoni"): 6,
        (date(2026, 12, 9), "Large cheese"): 1, (date(2026, 12, 9), "Large pepperoni"): 0}


def test_a_missing_pie_never_replaces_a_saved_number(quiet):
    add_sales(quiet, date(2026, 12, 8), large_pepperoni=30)
    save(quiet, "2026-12-07,Pepperoni,Large,5\n2026-12-08,Cheese,Large,4\n")
    assert sold(quiet)[date(2026, 12, 8), "Large pepperoni"] == 30


def test_the_same_file_twice_adds_nothing_and_a_changed_one_updates(quiet):
    text = "2026-12-07,Cheese,Large,5\n2026-12-08,Cheese,Large,6\n"
    first = save(quiet, text)
    again = save(quiet, text)
    assert (first.new, first.changed, first.same) == (2, 0, 0) and (again.new, again.changed, again.same) == (0, 0, 2)
    changed = save(quiet, "2026-12-08,Cheese,Large,60\n2026-12-09,Cheese,Large,7\n")
    assert (changed.new, changed.changed, changed.same) == (1, 1, 0)
    assert list(sold(quiet).values()) == [5, 60, 7]


def test_days_without_sales_can_be_closed_but_are_never_zeros(quiet):
    text = "2026-12-07,Cheese,Large,5\n2026-12-08,Cheese,Large,0\n2026-12-10,Cheese,Large,6\n"
    gaps = [date(2026, 12, 8), date(2026, 12, 9)]
    assert look(quiet, text).missing == gaps
    with pytest.raises(Problem, match="Only days without sales"):
        save(quiet, text, [MONDAY])
    save(quiet, text, gaps[:1])
    assert set(closed_between(quiet, MONDAY, TODAY)) == {gaps[0]}
    assert len(sold(quiet)) == 2 and look(quiet, text).missing == gaps[1:]


def test_a_weekday_that_is_often_missing_is_offered_together(quiet):
    days = [MONDAY + timedelta(days=n) for n in range(-21, 15)]
    text = "".join(f"{day},Cheese,Large,5\n" for day in days if day.weekday() != 0 or day == days[0])
    assert look(quiet, text).weekdays_off == [(0, "Monday", 4)]


def test_sales_on_a_closed_day_are_a_mistake(quiet):
    close_day(quiet, date(2026, 12, 8), "Burst pipe")
    [(line, message)] = look(quiet, "2026-12-07,Cheese,Large,5\n2026-12-08,Cheese,Large,6\n").errors
    assert line == 3 and "marked closed" in message
    assert look(quiet, "2026-12-07,Cheese,Large,5\n2026-12-08,Cheese,Large,0\n").errors == []


def test_fewer_pies_than_the_deals_already_recorded(quiet):
    pie = named(quiet, MenuItem, "Large cheese").id
    add_sales(quiet, MONDAY, large_cheese=20)
    deal = Deal(title="2 for $28", items=[{"menu_item_id": pie, "quantity": 2}], price_cents=2800, status="ended",
                starts_on=MONDAY, ends_on=MONDAY, weekdays=[0])
    quiet.add(deal)
    quiet.flush()
    quiet.add(DealSale(deal_id=deal.id, sold_on=MONDAY, quantity=8))
    quiet.flush()
    [(line, message)] = look(quiet, "2026-12-07,Cheese,Large,15\n").errors
    assert line == 2 and "The deals sold include 16 Large cheese" in message
    assert look(quiet, "2026-12-07,Cheese,Large,16\n").errors == []


def test_saving_retrains_is_logged_and_unfinished_files_are_dropped(quiet):
    start(quiet, "2026-12-01,Cheese,Large,5\n")
    save(quiet, "2026-12-07,Cheese,Large,5\n")
    [upload] = quiet.scalars(select(SalesUpload)).all()
    assert upload.saved_at and upload.content is None
    [run] = quiet.scalars(select(ForecastBacktest)).all()
    assert (run.trained_on, run.method, run.used, run.periods, run.size_mae) == (TODAY, "weekday", True, 0, None)
    [entry] = quiet.scalars(select(AuditLog).where(AuditLog.action == "sales_imported")).all()
    assert entry.details == {"new": 1, "changed": 0}
