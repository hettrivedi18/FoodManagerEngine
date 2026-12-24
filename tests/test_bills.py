from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from conftest import END_DATE, MANAGER, TODAY, named, user
from fme.bills import Line, mark_paid, save_bill, status
from fme.costing import food_cost_pct, recipe_cost
from fme.models import AuditLog, Bill, Ingredient, MenuItem, PriceHistory, Supplier
from fme.shop import Problem


@pytest.fixture
def bill(engine, quiet):
    """bill(price, day) saves a bill for one case of mozzarella."""
    maria_id, supplier_id = user(engine, MANAGER).id, named(quiet, Supplier, "Lakeside Foods").id

    def bill(price, billed_on=END_DATE, pack_size=20, **extra):
        cheese = named(quiet, Ingredient, "Mozzarella")
        return save_bill(quiet, maria_id, TODAY, supplier_id, price, billed_on,
                         lines=[Line(cheese, 1, Decimal(pack_size), price)], **extra)
    return bill


def price_changes(session):
    return session.scalars(select(AuditLog).where(AuditLog.action == "price_changed")).all()


def test_30_cents_more_a_pound_updates_the_large_cheese(quiet, bill):
    saved, changed = bill(5800)
    large = named(quiet, MenuItem, "Large cheese")
    assert [item.name for item in changed] == ["Mozzarella"]
    assert (recipe_cost(large.recipe), food_cost_pct(large)) == (Decimal("3.57"), Decimal("19.8"))
    [row] = price_changes(quiet)
    assert (row.details["from_cents"], row.details["to_cents"], row.details["bill_id"]) == (5200, 5800, saved.id)
    history = quiet.scalars(select(PriceHistory.pack_price_cents).where(
        PriceHistory.ingredient_id == changed[0].id).order_by(PriceHistory.effective_on))
    assert history.all() == [5200, 5800]


def test_an_older_bill_is_saved_but_does_not_change_the_price(quiet, bill):
    bill(5800)
    assert bill(4000, END_DATE - timedelta(days=3))[1] == []
    assert named(quiet, Ingredient, "Mozzarella").pack_price_cents == 5800
    assert len(price_changes(quiet)) == 1


def test_the_same_price_is_not_a_change(quiet, bill):
    assert bill(5200)[1] == [] and price_changes(quiet) == []


def test_a_new_pack_size_changes_the_unit_cost(quiet, bill):
    bill(2600, pack_size=5)
    cheese = named(quiet, Ingredient, "Mozzarella")
    assert (cheese.unit_cost, cheese.pack_label) == (Decimal("5.2"), "5 lb pack")


@pytest.mark.parametrize("due, expected", [(-1, "overdue"), (0, "due soon"), (7, "due soon"), (8, "unpaid"), (None, "unpaid")])
def test_status(due, expected):
    due_on = None if due is None else TODAY + timedelta(days=due)
    assert status(Bill(due_on=due_on), TODAY) == expected
    assert status(Bill(due_on=due_on, paid_on=TODAY), TODAY) == "paid"


def test_refused_bills(quiet, bill):
    saved, _ = bill(5200, number="A1")
    for wrong in (lambda: bill(5200, number="A1"), lambda: bill(5200, TODAY + timedelta(days=1)),
                  lambda: bill(5200, due_on=END_DATE - timedelta(days=1)), lambda: bill(0),
                  lambda: bill(5200, pack_size=0)):
        with pytest.raises(Problem):
            wrong()
    mark_paid(saved, TODAY)
    with pytest.raises(Problem):
        mark_paid(saved, TODAY)


def test_bill_form(quiet, log_in, nine_am):
    maria = log_in(MANAGER)
    cheese = named(quiet, Ingredient, "Mozzarella").id
    form = {"supplier_id": named(quiet, Supplier, "Lakeside Foods").id, "total": "$1,058.00", "billed_on": END_DATE,
            "number": "LF-9", f"packs_{cheese}": "1"}
    page = maria.post("/bills/new", data=form)
    assert page.status_code == 400 and "price per pack" in page.text and 'value="LF-9"' in page.text
    assert maria.post("/bills/new", data={**form, f"price_{cheese}": "58.00"}).status_code == 302
    assert "$1,058.00" in maria.get("/bills").text
    assert "$3.57" in maria.get("/recipes").text
    bill_id = quiet.scalar(select(Bill.id))
    maria.post(f"/bills/{bill_id}/paid")
    assert "✓ Paid" in maria.get("/bills").text


def test_recipe_form(quiet, log_in):
    maria = log_in(MANAGER)
    item = named(quiet, MenuItem, "Large cheese")
    form = {"price": "18.99", "dough_ball_oz": "20",
            **{f"portion_{line.id}": line.portion for line in item.recipe.lines}}
    assert maria.post(f"/recipes/{item.id}", data=form).status_code == 302
    quiet.expire_all()
    # Both large pies get the 20 oz ball, and 60% of it is flour.
    for name in ("Large cheese", "Large pepperoni"):
        recipe = named(quiet, MenuItem, name).recipe
        assert (recipe.dough_ball_oz, recipe.lines[0].portion) == (20, 12)
    row = quiet.scalar(select(AuditLog).where(AuditLog.action == "menu_price_changed"))
    assert row.details == {"menu_item_id": item.id, "from_cents": 1799, "to_cents": 1899}
    assert maria.post(f"/recipes/{item.id}", data={**form, "price": "0"}).status_code == 400
