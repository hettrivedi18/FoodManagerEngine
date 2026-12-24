"""Supplier bills. A bill's lines set the latest ingredient prices."""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select

from fme.models import Bill, BillLine, Ingredient, Order, PriceHistory
from fme.security import record_audit
from fme.shop import Problem

DUE_SOON = timedelta(days=7)


@dataclass
class Line:
    ingredient: Ingredient
    packs: int
    pack_size: Decimal
    pack_price_cents: int


def status(bill, today):
    if bill.paid_on:
        return "paid"
    if bill.due_on and bill.due_on < today:
        return "overdue"
    return "due soon" if bill.due_on and bill.due_on <= today + DUE_SOON else "unpaid"


def save_bill(session, user_id, today, supplier_id, total_cents, billed_on, due_on=None, number=None,
              order_id=None, lines=()):
    """Save a bill and update prices from its lines. Returns the bill and the ingredients whose price changed."""
    if billed_on > today:
        raise Problem("The bill date can't be in the future.")
    if due_on and due_on < billed_on:
        raise Problem("The due date can't be before the bill date.")
    if total_cents <= 0:
        raise Problem("Enter the bill's total.")
    if number and session.scalar(select(Bill.id).where(Bill.supplier_id == supplier_id, Bill.number == number)):
        raise Problem(f"Bill {number} from this supplier is already saved.")
    if order_id:
        order = session.get(Order, order_id)
        if order is None or order.supplier_id != supplier_id:
            raise Problem("That order is from a different supplier.")
        if session.scalar(select(Bill.id).where(Bill.order_id == order_id)):
            raise Problem("That order already has a bill.")
    for line in lines:
        if line.packs <= 0 or line.pack_size <= 0 or line.pack_price_cents <= 0:
            raise Problem(f"{line.ingredient.name}: packs, pack size and price must be above zero.")
    bill = Bill(supplier_id=supplier_id, order_id=order_id, number=number, total_cents=total_cents,
                billed_on=billed_on, due_on=due_on)
    session.add(bill)
    session.flush()
    changed = []
    for line in lines:
        session.add(BillLine(bill_id=bill.id, ingredient_id=line.ingredient.id, packs=line.packs,
                             pack_size=line.pack_size, pack_price_cents=line.pack_price_cents))
        if _update_price(session, user_id, bill, line):
            changed.append(line.ingredient)
    session.flush()
    return bill, changed


def _update_price(session, user_id, bill, line):
    item = line.ingredient
    newest = session.scalar(
        select(func.max(PriceHistory.effective_on)).where(PriceHistory.ingredient_id == item.id))
    session.add(PriceHistory(ingredient_id=item.id, pack_size=line.pack_size,
                             pack_price_cents=line.pack_price_cents, effective_on=bill.billed_on))
    same = (item.pack_size, item.pack_price_cents) == (line.pack_size, line.pack_price_cents)
    if same or (newest and newest > bill.billed_on):  # an older bill never replaces a newer price
        return False
    record_audit(session, user_id, "price_changed", ingredient_id=item.id, bill_id=bill.id,
                 from_cents=item.pack_price_cents, to_cents=line.pack_price_cents,
                 from_pack_size=str(item.pack_size), to_pack_size=str(line.pack_size))
    if item.pack_size != line.pack_size:
        item.pack_label = f"{line.pack_size.normalize():f} {item.unit} pack"
    item.pack_size, item.pack_price_cents = line.pack_size, line.pack_price_cents
    return True


def mark_paid(bill, today):
    if bill.paid_on:
        raise Problem("That bill is already paid.")
    bill.paid_on = today
