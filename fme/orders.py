"""Supplier orders: draft -> approved -> sent -> received."""
from sqlalchemy import delete, select, update

from fme.models import Order, OrderLine, Supplier
from fme.security import record_audit
from fme.shop import Problem

STEPS = ("draft", "approved", "sent", "received")
MAX_PACKS = 1000


def total_cents(order):
    """What was ordered, or what arrived once it's received."""
    return sum((line.packs if line.packs_received is None else line.packs_received) * line.pack_price_cents
               for line in order.lines)


def create_order(session, supplier_id, needed_on=None):
    order = Order(supplier_id=supplier_id, needed_on=needed_on)
    session.add(order)
    session.flush()
    return order


def _need_draft(order):
    if order.status != "draft":
        raise Problem("This order is already approved, so it can't be changed.")


def set_line(session, order, ingredient, packs):
    """Set how many packs to order, at today's price. 0 removes the line."""
    _need_draft(order)
    if not 0 <= packs <= MAX_PACKS:
        raise Problem(f"Packs must be from 0 to {MAX_PACKS}.")
    line = session.scalar(select(OrderLine).where(
        OrderLine.order_id == order.id, OrderLine.ingredient_id == ingredient.id))
    if packs == 0:
        if line:
            session.delete(line)
    else:
        if line is None:
            line = OrderLine(order_id=order.id, ingredient_id=ingredient.id)
            session.add(line)
        line.packs, line.pack_size = packs, ingredient.pack_size
        line.pack_price_cents = ingredient.pack_price_cents
    session.flush()
    session.expire(order, ["lines"])


def add_to_draft(session, ingredient, packs):
    """Put an ingredient on its usual supplier's draft, making one if needed.

    Tapping twice doesn't order twice: the line is raised to `packs`, never added to.
    """
    supplier_id = session.scalar(
        select(Order.supplier_id).join(OrderLine, OrderLine.order_id == Order.id)
        .where(OrderLine.ingredient_id == ingredient.id).order_by(Order.id.desc()).limit(1))
    if supplier_id is None:
        suppliers = session.scalars(select(Supplier.id)).all()
        if len(suppliers) != 1:
            raise Problem(f"Start an order and choose who supplies {ingredient.name}. After that it's one tap.")
        supplier_id = suppliers[0]
    order = session.scalar(
        select(Order).where(Order.supplier_id == supplier_id, Order.status == "draft")
        .order_by(Order.id.desc()).limit(1)) or create_order(session, supplier_id)
    already = next((line.packs for line in order.lines if line.ingredient_id == ingredient.id), 0)
    set_line(session, order, ingredient, max(already, packs))
    return order


def advance(session, order, to, user_id, today, arrived=None):
    """Move an order one step. `arrived` maps line id to packs, for a delivery that wasn't complete."""
    if to not in STEPS[1:] or order.status != STEPS[STEPS.index(to) - 1]:
        raise Problem(f"This order is {order.status}, so it can't be marked {to}.")
    if not order.lines:
        raise Problem("Add something to the order first.")
    if to == "received":
        for line in order.lines:
            packs = (arrived or {}).get(line.id, line.packs)
            if not 0 <= packs <= MAX_PACKS:
                raise Problem(f"Packs must be from 0 to {MAX_PACKS}.")
            line.packs_received = packs
        session.flush()
    # Checked again in the update, in case someone else moved it meanwhile.
    moved = session.execute(
        update(Order).where(Order.id == order.id, Order.status == order.status)
        .values(status=to, received_on=today if to == "received" else None)
        .execution_options(synchronize_session=False))
    if moved.rowcount != 1:
        raise Problem("Someone else just changed this order. Reload the page.")
    session.expire(order)
    if to == "approved":
        record_audit(session, user_id, "order_approved", order_id=order.id, total_cents=total_cents(order))


def delete_draft(session, order):
    _need_draft(order)
    session.execute(delete(OrderLine).where(OrderLine.order_id == order.id))
    session.execute(delete(Order).where(Order.id == order.id))
