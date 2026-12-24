import pytest
from sqlalchemy import select

from conftest import MANAGER, TODAY, named, user
from fme.models import AuditLog, Ingredient, Order, Supplier
from fme.orders import STEPS, add_to_draft, advance, create_order, delete_draft, set_line, total_cents
from fme.shop import Problem


@pytest.fixture
def order(quiet):
    """A draft for 14 cases of mozzarella."""
    order = create_order(quiet, named(quiet, Supplier, "Lakeside Foods").id)
    set_line(quiet, order, named(quiet, Ingredient, "Mozzarella"), 14)
    return order


@pytest.fixture
def maria_id(engine, pizzo):
    return user(engine, MANAGER).id


def test_14_cases_cost_728_dollars(order):
    assert total_cents(order) == 72800


def test_every_step_in_order_with_one_audit_row(quiet, order, maria_id):
    for step in STEPS[1:]:
        for wrong in set(STEPS + ("lost", None)) - {step}:
            with pytest.raises(Problem):
                advance(quiet, order, wrong, maria_id, TODAY)
        advance(quiet, order, step, maria_id, TODAY)
        assert order.status == step
        assert order.received_on == (TODAY if step == "received" else None)
    with pytest.raises(Problem):
        advance(quiet, order, "received", maria_id, TODAY)
    rows = quiet.scalars(select(AuditLog).where(AuditLog.action == "order_approved")).all()
    assert [(row.user_id, row.details) for row in rows] == [
        (maria_id, {"order_id": order.id, "total_cents": 72800})]


def test_short_delivery(quiet, order, maria_id):
    for step in ("approved", "sent"):
        advance(quiet, order, step, maria_id, TODAY)
    advance(quiet, order, "received", maria_id, TODAY, {order.lines[0].id: 13})
    assert (order.lines[0].packs, order.lines[0].packs_received) == (14, 13)
    assert total_cents(order) == 67600


def test_an_approved_order_is_locked(quiet, order, maria_id):
    cheese = named(quiet, Ingredient, "Mozzarella")
    advance(quiet, order, "approved", maria_id, TODAY)
    for change in (lambda: set_line(quiet, order, cheese, 1), lambda: delete_draft(quiet, order)):
        with pytest.raises(Problem):
            change()
    cheese.pack_price_cents = 9900  # a later price doesn't change it either
    quiet.flush()
    assert total_cents(order) == 72800


def test_an_empty_order_cannot_be_approved(quiet, order, maria_id):
    set_line(quiet, order, named(quiet, Ingredient, "Mozzarella"), 0)
    with pytest.raises(Problem, match="Add something"):
        advance(quiet, order, "approved", maria_id, TODAY)


def test_add_to_draft_twice_orders_once(quiet, order, maria_id):
    cheese = named(quiet, Ingredient, "Mozzarella")
    assert add_to_draft(quiet, cheese, 15).id == add_to_draft(quiet, cheese, 15).id == order.id
    assert [line.packs for line in order.lines] == [15]
    advance(quiet, order, "approved", maria_id, TODAY)
    again = add_to_draft(quiet, cheese, 2)
    assert again.id != order.id and (again.supplier_id, again.status) == (order.supplier_id, "draft")
    with pytest.raises(Problem, match="choose who supplies"):
        add_to_draft(quiet, named(quiet, Ingredient, "Chicken wings"), 1)


def test_order_pages(quiet, log_in, nine_am):
    maria = log_in(MANAGER)
    supplier, cheese = named(quiet, Supplier, "Lakeside Foods").id, named(quiet, Ingredient, "Mozzarella").id
    path = maria.post("/orders", data={"supplier_id": supplier}).location
    maria.post(f"{path}/lines", data={"ingredient_id": cheese, "packs": 14})
    assert "$728.00" in maria.get(path).text
    assert maria.post(f"{path}/advance", data={"to": "received"}).status_code == 400
    for step in ("approved", "sent"):
        assert maria.post(f"{path}/advance", data={"to": step}).status_code == 302
    line = quiet.scalar(select(Order).where(Order.status == "sent")).lines[0].id
    maria.post(f"{path}/advance", data={"to": "received", f"arrived_{line}": 13})
    assert "13 of 14 packs arrived" in maria.get(path).text
    bill = maria.get(f"/bills/new?order={path.rsplit('/', 1)[1]}").text
    assert 'value="676.00"' in bill and 'value="13"' in bill and 'value="52.00"' in bill
