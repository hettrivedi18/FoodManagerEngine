"""The manager's goals, and how yesterday or the last 7 days compare."""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select

from fme.costing import dough_cost, exact_cost, round_half_up
from fme.deals import discounts
from fme.models import GOAL_METRICS, DailySale, DoughBatch, Goal, MenuItem, Recipe
from fme.pay import labor_cost
from fme.shop import Problem, now_utc

LABELS = {"sales": "Sales", "food_cost_pct": "Food cost", "labor_cost_pct": "Labor cost", "waste": "Dough waste"}
HIGHER_IS_BETTER = {"sales"}


def sold(session, first, last):
    """[(menu item, pies)] for a range of days. Empty if no sales were entered."""
    return [(session.get(MenuItem, sale.menu_item_id), sale.quantity) for sale in
            session.scalars(select(DailySale).where(DailySale.sold_on.between(first, last)))]


def sales_dollars(pies, discount=0):
    """Before tax. `discount` is what deals took off the menu prices, from discounts()."""
    return sum((Decimal(item.price_cents) * quantity / 100 for item, quantity in pies), Decimal(0)) - discount


def food_cost_percent(pies, discount=0):
    """Recipe cost of the pies sold, at the latest prices, as a percentage of sales. None with no sales."""
    sales = sales_dollars(pies, discount)
    if not sales:
        return None
    return round_half_up(sum(exact_cost(item.recipe) * quantity for item, quantity in pies) / sales * 100, 1)


def waste_dollars(session, first, last):
    """What the tossed dough cost."""
    recipes = {recipe.size: recipe for recipe in session.scalars(select(Recipe).order_by(Recipe.id.desc()))}
    batches = session.scalars(select(DoughBatch).where(DoughBatch.tossed_on.between(first, last)))
    return round_half_up(
        sum((batch.balls_tossed * dough_cost(recipes[batch.size]) for batch in batches), Decimal(0)), 2)


@dataclass
class Result:
    goal: Goal
    value: Decimal | None  # None: can't be worked out yet
    why: str = ""          # why there is no value

    @property
    def name(self):
        return LABELS[self.goal.metric]

    @property
    def percent(self):
        return self.goal.metric.endswith("_pct")

    @property
    def higher_is_better(self):
        return self.goal.metric in HIGHER_IS_BETTER

    @property
    def hit(self):
        """Exactly on the goal counts as a hit."""
        if self.value is None:
            return None
        return self.value >= self.goal.target if self.higher_is_better else self.value <= self.goal.target

    @property
    def miss_by(self):
        return abs(self.value - self.goal.target)


def results(session, today):
    """One Result per goal. Daily goals look at yesterday, weekly ones at the 7 days ending yesterday."""
    goals = {goal.metric: goal for goal in session.scalars(select(Goal))}
    last, found = today - timedelta(days=1), []
    for metric in GOAL_METRICS:
        goal = goals.get(metric)
        if goal is None:
            continue
        first = last if goal.period == "day" else today - timedelta(days=7)
        if metric == "labor_cost_pct":
            cost = labor_cost(session, first, last, now_utc(session))
            sales = sales_dollars(sold(session, first, last), discounts(session, first, last))
            found.append(Result(goal, round_half_up(cost / sales * 100, 1)) if sales and cost is not None else
                         Result(goal, None, "No sales entered" if not sales else "No published shifts"))
        elif metric == "waste":
            found.append(Result(goal, waste_dollars(session, first, last)))
        else:
            pies, discount = sold(session, first, last), discounts(session, first, last)
            value = None
            if pies:
                value = (food_cost_percent if metric == "food_cost_pct" else sales_dollars)(pies, discount)
            found.append(Result(goal, value, "" if value is not None else "No sales entered"))
    return found


def set_goal(session, metric, period, target):
    """Save a goal, or remove it when `target` is None."""
    if metric not in GOAL_METRICS or period not in ("day", "week"):
        raise Problem("Choose a goal per day or per week.")
    goal = session.scalar(select(Goal).where(Goal.metric == metric))
    if target is None:
        if goal:
            session.delete(goal)
    else:
        if target < 0 or (metric == "sales" and target == 0) or (metric.endswith("_pct") and not 0 < target <= 100):
            raise Problem(f"That isn't a possible {LABELS[metric].lower()} goal.")
        if goal is None:
            goal = Goal(metric=metric)
            session.add(goal)
        goal.period, goal.target = period, target
    session.flush()
