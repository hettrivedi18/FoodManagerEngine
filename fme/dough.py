"""How many dough balls to make tonight, the flour for them, and dough that is getting old."""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select

from fme.costing import FLOUR, FLOUR_SHARE
from fme.forecast import forecast, round_up
from fme.inventory import find_ingredient, on_hand, on_the_way, packs_to_order
from fme.models import SIZES, DoughBatch, Ingredient, Recipe
from fme.shop import Problem

DAYS_AHEAD = 2
GOOD_FOR_DAYS = 3


def flour_needed(balls, ball_oz):
    """Unrounded pounds of flour. Both arguments are keyed by size."""
    return sum((count * ball_oz[size] for size, count in balls.items() if count), Decimal(0)) * FLOUR_SHARE / 16


def ball_weights(session):
    return dict(session.execute(select(Recipe.size, Recipe.dough_ball_oz)).all())


@dataclass
class DoughPlan:
    for_day: date
    balls: dict          # by size, for the whole day
    made: dict           # already made tonight
    missing: list        # pies the forecast has too little history for
    weights: dict        # ounces per ball
    flour: Ingredient | None
    flour_need: Decimal  # for the balls still to make
    flour_have: Decimal | None  # None: never counted
    packs: int           # to order, after what's on the way

    @property
    def to_make(self):
        return {size: max(0, self.balls[size] - self.made[size]) for size in SIZES}

    @property
    def need_lb(self):
        return round_up(self.flour_need)

    @property
    def have_lb(self):
        return int(self.flour_have or 0)

    @property
    def short_lb(self):
        """Whole pounds, matching the two numbers shown next to it."""
        if self.flour_have is None or self.flour_have >= self.flour_need:
            return 0
        return self.need_lb - self.have_lb


def dough_plan(session, today):
    for_day = today + timedelta(days=DAYS_AHEAD)
    expected = forecast(session, [for_day], today)[for_day]
    made = dict.fromkeys(SIZES, 0)
    for batch in session.scalars(select(DoughBatch).where(DoughBatch.made_on == today)):
        made[batch.size] += batch.balls
    flour = find_ingredient(session, FLOUR)
    plan = DoughPlan(
        for_day=for_day, balls=expected.sizes, made=made, missing=expected.missing, weights=ball_weights(session),
        flour=flour, flour_need=Decimal(0), flour_have=None, packs=0)
    plan.flour_need = flour_needed(plan.to_make, plan.weights)
    if flour:
        plan.flour_have = on_hand(session, flour, today).quantity
    if plan.flour_have is not None:
        plan.packs = packs_to_order(
            plan.flour_need, plan.flour_have + on_the_way(session, flour), flour.pack_size)
    return plan


def freshness(batch, today):
    """'ok', 'today' (last good day) or 'old' (waste risk)."""
    age = (today - batch.made_on).days
    return "ok" if age < GOOD_FOR_DAYS else "today" if age == GOOD_FOR_DAYS else "old"


def open_batches(session):
    """Dough still in the cooler, oldest first."""
    return session.scalars(
        select(DoughBatch).where(DoughBatch.balls_left > 0).order_by(DoughBatch.made_on, DoughBatch.id)).all()


def log_batch(session, today, size, balls):
    if size not in SIZES:
        raise Problem("Choose large or medium.")
    if not 0 < balls <= 5000:
        raise Problem("Enter how many dough balls you made.")
    if size not in ball_weights(session):
        raise Problem(f"Add a {size} pie recipe first.")
    session.add(DoughBatch(made_on=today, size=size, balls=balls, balls_left=balls))
    session.flush()


def set_left(batch, left):
    """Record how many are left; the rest were used."""
    if not 0 <= left <= batch.balls_left:
        raise Problem(f"Enter a number from 0 to {batch.balls_left}.")
    batch.balls_left = left


def toss(batch, today):
    """Throw away everything left in the batch."""
    if not batch.balls_left:
        raise Problem("There's nothing left in that batch.")
    batch.balls_tossed, batch.balls_left, batch.tossed_on = batch.balls_left, 0, today
