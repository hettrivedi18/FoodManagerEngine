"""Stock on hand, and the cheese check (what recipes say vs. what was used).

Counts are taken after closing, so a count already includes that day's sales
and deliveries.
"""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select

from fme import deals as deal_rules
from fme.costing import CHEESE, FLOUR, FLOUR_SHARE, YEAST, portion_in_stock_units
from fme.events import closed_between
from fme.forecast import forecast, round_up
from fme.models import (
    DailySale, DoughBatch, Ingredient, InventoryCount, MenuItem, Order, OrderLine, Recipe,
)
from fme.shop import Problem

CHECK_DAYS = 7


def find_ingredient(session, name):
    return session.scalar(select(Ingredient).where(Ingredient.name == name))


def latest_count(session, ingredient, on_or_before):
    """The last count by that day. If a day was counted twice, the second count stands."""
    return session.scalar(
        select(InventoryCount)
        .where(InventoryCount.ingredient_id == ingredient.id, InventoryCount.counted_on <= on_or_before)
        .order_by(InventoryCount.counted_on.desc(), InventoryCount.id.desc()).limit(1))


def received(session, ingredient, after, through):
    """What suppliers delivered after one day, up to and including another."""
    lines = session.scalars(
        select(OrderLine).join(Order, Order.id == OrderLine.order_id).where(
            OrderLine.ingredient_id == ingredient.id, Order.status == "received",
            Order.received_on > after, Order.received_on <= through))
    return sum((line.packs_received * line.pack_size for line in lines), Decimal(0))


def on_the_way(session, ingredient):
    lines = session.scalars(
        select(OrderLine).join(Order, Order.id == OrderLine.order_id).where(
            OrderLine.ingredient_id == ingredient.id, Order.status.in_(("approved", "sent"))))
    return sum((line.packs * line.pack_size for line in lines), Decimal(0))


def per_pie(item, ingredient):
    """How much of an ingredient one pie takes, in the ingredient's unit."""
    return sum((portion_in_stock_units(line) for line in item.recipe.lines
                if line.ingredient_id == ingredient.id), Decimal(0))


def recipe_use(session, ingredient, after, through):
    """What the pies sold should have used."""
    sold = session.execute(
        select(DailySale.menu_item_id, func.sum(DailySale.quantity))
        .where(DailySale.sold_on > after, DailySale.sold_on <= through)
        .group_by(DailySale.menu_item_id)).all()
    return sum((quantity * per_pie(session.get(MenuItem, item_id), ingredient) for item_id, quantity in sold),
               Decimal(0))


def dough_use(session, ingredient, after, through):
    """Flour, or yeast, oil and salt, in the dough made."""
    weights = dict(session.execute(select(Recipe.size, Recipe.dough_ball_oz)).all())
    batches = session.scalars(
        select(DoughBatch).where(DoughBatch.made_on > after, DoughBatch.made_on <= through)).all()
    if ingredient.name == YEAST:
        return sum((Decimal(batch.balls) for batch in batches), Decimal(0))
    return sum((batch.balls * weights[batch.size] * FLOUR_SHARE / 16 for batch in batches), Decimal(0))


@dataclass
class Stock:
    ingredient: Ingredient
    quantity: Decimal | None = None  # None: never counted
    counted_on: object = None


def on_hand(session, ingredient, today):
    """Last count, plus deliveries, minus expected use since."""
    count = latest_count(session, ingredient, today)
    if count is None:
        return Stock(ingredient)
    use = dough_use if ingredient.name in (FLOUR, YEAST) else recipe_use
    left = (count.quantity + received(session, ingredient, count.counted_on, today)
            - use(session, ingredient, count.counted_on, today))
    return Stock(ingredient, max(left, Decimal(0)), count.counted_on)


@dataclass
class Need:
    ingredient: Ingredient
    have: Decimal | None  # None: never counted
    need: Decimal
    packs: int  # to order, after what's on the way


def packs_to_order(need, have, pack_size):
    """Whole packs that cover the gap."""
    return round_up(max(need - have, Decimal(0)) / pack_size)


def pie_needs(session, results):
    """{ingredient: amount} for forecasts' pies, by recipe card. Flour and yeast follow the dough made instead."""
    found = {}
    for ingredient in session.scalars(select(Ingredient).order_by(Ingredient.id)):
        if ingredient.name not in (FLOUR, YEAST):
            found[ingredient] = sum((pies * per_pie(item, ingredient)
                                     for result in results for item, pies in result.pies.items()), Decimal(0))
    return found


def compare_stock(session, ingredient, need, today):
    have = on_hand(session, ingredient, today).quantity
    packs = 0 if have is None else packs_to_order(
        need, have + on_the_way(session, ingredient), ingredient.pack_size)
    return Need(ingredient, have, need, packs)


def needs_through(session, today, through):
    """Stock against the pies expected by the end of `through`, leaving out today once its sales are entered."""
    sold_today = session.scalar(select(func.count()).select_from(DailySale).where(DailySale.sold_on == today))
    day, days = today + timedelta(days=1 if sold_today else 0), []
    while day <= through:
        days.append(day)
        day += timedelta(days=1)
    expected = forecast(session, days, today)
    return [compare_stock(session, ingredient, need, today)
            for ingredient, need in pie_needs(session, expected.values()).items()]


def shortages(session, today, through):
    """Ingredients, other than those for dough, that run out before the end of `through`."""
    return [need for need in needs_through(session, today, through) if need.packs]


@dataclass
class CheeseCheck:
    start: object  # the opening count's day; use is counted from the day after
    end: object
    recipe: Decimal
    used: Decimal
    unit_cost: Decimal
    missing_days: list  # no sales entered, so the recipe figure is too low

    @property
    def over(self):
        return self.used - self.recipe

    @property
    def cost(self):
        """Dollars, unrounded; negative when less was used than recipes say."""
        return self.over * self.unit_cost


def cheese_check(session, today):
    """Compare the last count with the one a week or more before it, or None if there aren't two."""
    cheese = find_ingredient(session, CHEESE)
    closing = cheese and latest_count(session, cheese, today)
    if not closing:
        return None
    opening = latest_count(session, cheese, closing.counted_on - timedelta(days=CHECK_DAYS))
    if opening is None:  # less than a week of counts: go back as far as they do
        opening = session.scalar(
            select(InventoryCount)
            .where(InventoryCount.ingredient_id == cheese.id, InventoryCount.counted_on < closing.counted_on)
            .order_by(InventoryCount.counted_on, InventoryCount.id.desc()).limit(1))
    if opening is None:
        return None
    start, end = opening.counted_on, closing.counted_on
    entered = set(session.scalars(
        select(DailySale.sold_on).where(DailySale.sold_on > start, DailySale.sold_on <= end).distinct()))
    closed = closed_between(session, start, end)
    days = [day for n in range((end - start).days) if (day := start + timedelta(days=n + 1)) not in closed]
    return CheeseCheck(
        start=start, end=end, recipe=recipe_use(session, cheese, start, end),
        used=opening.quantity + received(session, cheese, start, end) - closing.quantity,
        unit_cost=cheese.unit_cost, missing_days=[day for day in days if day not in entered])


def save_counts(session, counted_on, quantities, today):
    """`quantities` maps ingredient id to the amount left."""
    if counted_on > today:
        raise Problem("The count date can't be in the future.")
    if not quantities:
        raise Problem("Enter at least one count.")
    session.add_all(InventoryCount(ingredient_id=ingredient_id, counted_on=counted_on, quantity=quantity)
                    for ingredient_id, quantity in quantities.items())
    session.flush()


def save_sales(session, sold_on, quantities, today, deals=None):
    """Save pies sold by menu item id, and deals sold by deal id, replacing that day's earlier numbers.

    Pies sold include the pies in deals.
    """
    if sold_on > today:
        raise Problem("The sales date can't be in the future.")
    if not quantities:
        raise Problem("Enter at least one number. Use 0 if you sold none.")
    if closed_between(session, sold_on, sold_on):
        raise Problem("That day is marked closed. Remove it from Events & closed days first.")
    saved = {sale.menu_item_id: sale
             for sale in session.scalars(select(DailySale).where(DailySale.sold_on == sold_on))}
    for item_id, quantity in quantities.items():
        if item_id in saved:
            saved[item_id].quantity = quantity
        else:
            session.add(DailySale(menu_item_id=item_id, sold_on=sold_on, quantity=quantity))
    session.flush()
    deal_rules.save_deal_sales(session, sold_on, deals or {})
