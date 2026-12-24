"""Deals: draft -> live -> ended, the profit check, and what deal orders do to sales."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select

from fme.costing import exact_cost, round_half_up
from fme.models import DailySale, Deal, DealSale, MenuItem
from fme.security import record_audit
from fme.shop import Problem

MAX_QUANTITY = 20


def pies(session, deal):
    """[(menu item, quantity)]"""
    return [(session.get(MenuItem, line["menu_item_id"]), line["quantity"]) for line in deal.items]


@dataclass
class Profit:
    """Dollars for one order of the deal, unrounded."""
    price: Decimal
    cost: Decimal
    full_price: Decimal

    @property
    def percent(self):
        return round_half_up(self.cost / self.price * 100, 1)

    @property
    def full_percent(self):
        return round_half_up(self.cost / self.full_price * 100, 1)

    @property
    def left(self):
        return self.price - self.cost

    @property
    def stamp(self):
        """Changes whenever the price or a cost does. Sent back to prove which check was seen."""
        return f"{self.price}:{round_half_up(self.cost, 6)}"


def profit(session, deal):
    lines = pies(session, deal)
    return Profit(
        price=Decimal(deal.price_cents) / 100,
        cost=sum((exact_cost(item.recipe) * quantity for item, quantity in lines), Decimal(0)),
        full_price=sum((Decimal(item.price_cents) * quantity / 100 for item, quantity in lines), Decimal(0)))


def save_deal(session, deal, title, quantities, price_cents, starts_on, ends_on, weekdays, today):
    """Create a draft (`deal` is None) or change one. `quantities` maps menu item id to pies in one order."""
    if deal is not None:
        _need_draft(deal)
    if not title:
        raise Problem("Enter a title, like 2 large pepperoni for $30.")
    items = [{"menu_item_id": item_id, "quantity": count} for item_id, count in quantities.items() if count]
    if not items:
        raise Problem("Choose at least one pie.")
    if any(line["quantity"] > MAX_QUANTITY for line in items):
        raise Problem(f"A deal can have at most {MAX_QUANTITY} of one pie.")
    if price_cents <= 0:
        raise Problem("The price must be above zero.")
    if ends_on < starts_on or ends_on < today:
        raise Problem("The last day can't be before the first day, or in the past.")
    if not weekdays:
        raise Problem("Choose at least one day of the week.")
    if not any((starts_on + timedelta(days=n)).weekday() in weekdays for n in range((ends_on - starts_on).days + 1)):
        raise Problem("None of those weekdays fall between the first and last day.")
    if deal is None:
        deal = Deal(status="draft")
    deal.title, deal.items, deal.price_cents = title, items, price_cents
    deal.starts_on, deal.ends_on, deal.weekdays = starts_on, ends_on, sorted(weekdays)
    session.add(deal)
    session.flush()
    return deal


def _need_draft(deal):
    if deal.status != "draft":
        raise Problem("Only a draft can be changed. End this deal and make a new one.")


def go_live(session, deal, checked, user_id, today):
    """`checked` is the stamp of the profit check the manager saw."""
    _need_draft(deal)
    if deal.ends_on < today:
        raise Problem("This deal's last day has passed. Change the dates first.")
    if any(item is None or not item.active for item, _ in pies(session, deal)):
        raise Problem("A pie in this deal is no longer on the menu.")
    result = profit(session, deal)
    if checked != result.stamp:
        raise Problem("Check the profit first. The price or an ingredient cost changed since you last saw it.")
    deal.status = "live"
    record_audit(session, user_id, "deal_live", deal_id=deal.id, price_cents=deal.price_cents,
                 food_cost_pct=str(result.percent))


def end_deal(session, deal, user_id, today):
    if state(deal, today) not in ("live", "coming"):
        raise Problem("This deal isn't live.")
    if deal.starts_on > today:
        deal.status = "draft"  # it never ran
    else:
        deal.status, deal.ends_on = "ended", today
    record_audit(session, user_id, "deal_ended", deal_id=deal.id)


def delete_draft(session, deal):
    _need_draft(deal)
    session.delete(deal)
    session.flush()


def state(deal, today):
    """draft, coming, live or ended. A live deal ends by itself after its last day."""
    if deal.status != "live":
        return deal.status
    return "coming" if today < deal.starts_on else "live" if today <= deal.ends_on else "ended"


def live_deals(session, today):
    return session.scalars(select(Deal).where(
        Deal.status == "live", Deal.starts_on <= today, Deal.ends_on >= today).order_by(Deal.ends_on, Deal.id)).all()


def deals_by_day(session, first, last):
    """{date: [Deal]} for every day a deal ran or will run."""
    found = defaultdict(list)
    for deal in session.scalars(select(Deal).where(
            Deal.status != "draft", Deal.starts_on <= last, Deal.ends_on >= first).order_by(Deal.id)):
        day, end = max(deal.starts_on, first), min(deal.ends_on, last)
        while day <= end:
            if day.weekday() in deal.weekdays:
                found[day].append(deal)
            day += timedelta(days=1)
    return dict(found)


# ---------- Deal orders ----------

def deal_sales(session, day):
    """{deal id: orders}"""
    return {row.deal_id: row.quantity
            for row in session.scalars(select(DealSale).where(DealSale.sold_on == day))}


def orders_sold(session, deal, first, last):
    return session.scalar(select(func.coalesce(func.sum(DealSale.quantity), 0)).where(
        DealSale.deal_id == deal.id, DealSale.sold_on.between(first, last)))


def save_deal_sales(session, day, quantities):
    """`quantities` maps deal id to orders. The day's pies, which include deal pies, must be saved first."""
    running = {deal.id for deal in deals_by_day(session, day, day).get(day, [])}
    saved = {row.deal_id: row for row in session.scalars(select(DealSale).where(DealSale.sold_on == day))}
    for deal_id, quantity in quantities.items():
        if deal_id not in running:
            raise Problem("That deal didn't run on that day.")
        if deal_id in saved:
            saved[deal_id].quantity = quantity
        elif quantity:
            session.add(DealSale(deal_id=deal_id, sold_on=day, quantity=quantity))
    session.flush()
    sold = dict(session.execute(
        select(DailySale.menu_item_id, DailySale.quantity).where(DailySale.sold_on == day)).all())
    check_deal_pies(session, deal_sales(session, day), sold)


def check_deal_pies(session, orders, sold):
    """One day's deal orders ({deal id: orders}) can't hold more pies than were sold ({menu item id: pies})."""
    in_deals = defaultdict(int)
    for deal_id, quantity in orders.items():
        for item, count in pies(session, session.get(Deal, deal_id)):
            in_deals[item] += count * quantity
    for item, count in in_deals.items():
        if count > sold.get(item.id, 0):
            raise Problem(f"The deals sold include {count} {item.name}, but only {sold.get(item.id, 0)} were sold. "
                          "Pies sold must include the pies in deals.")


def deal_share(session, before):
    """Of the orders a deal could have been, how many were, on past days with deal orders. None without any."""
    rows = session.scalars(select(DealSale).where(DealSale.sold_on < before)).all()
    if not rows:
        return None
    sold = {(sale.sold_on, sale.menu_item_id): sale.quantity for sale in session.scalars(
        select(DailySale).where(DailySale.sold_on.in_({row.sold_on for row in rows})))}
    possible = sum(min(sold.get((row.sold_on, line["menu_item_id"]), 0) // line["quantity"]
                       for line in session.get(Deal, row.deal_id).items) for row in rows)
    return min(Decimal(sum(row.quantity for row in rows)) / possible, Decimal(1)) if possible else None


def expected_discount(session, deals, pies, share):
    """Dollars the day's deals should take off menu prices. `pies` maps menu item to pies expected."""
    left, total = {item.id: count for item, count in pies.items()}, Decimal(0)
    for deal in deals:
        orders = share * min(left.get(line["menu_item_id"], Decimal(0)) / line["quantity"] for line in deal.items)
        for line in deal.items:
            if line["menu_item_id"] in left:
                left[line["menu_item_id"]] -= orders * line["quantity"]
        result = profit(session, deal)
        total += orders * (result.full_price - result.price)
    return total


def discounts(session, first, last):
    """Dollars deal orders took off menu prices."""
    total = Decimal(0)
    for row in session.scalars(select(DealSale).where(DealSale.sold_on.between(first, last))):
        result = profit(session, session.get(Deal, row.deal_id))
        total += (result.full_price - result.price) * row.quantity
    return total
