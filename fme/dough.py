"""How many dough balls to make tonight, the flour for them, and dough that is getting old."""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select

from fme.costing import FLOUR, FLOUR_SHARE
from fme.events import closed_between
from fme.forecast import forecast, round_up
from fme.inventory import find_ingredient, on_hand, on_the_way, packs_to_order
from fme.models import SIZES, DoughBatch, Ingredient, Recipe
from fme.shop import Problem

DAYS_AHEAD = 2
GOOD_FOR_DAYS = 3
NIGHTS = (2, 3, 1)  # days before to make a day's dough: the usual night, or the best one the shop is open


def flour_needed(balls, ball_oz):
    """Unrounded pounds of flour. Both arguments are keyed by size."""
    return sum((count * ball_oz[size] for size, count in balls.items() if count), Decimal(0)) * FLOUR_SHARE / 16


def ball_weights(session):
    return dict(session.execute(select(Recipe.size, Recipe.dough_ball_oz)).all())


def night_for(day, closed):
    """The night a day's dough is made, or None if the shop is closed on all of them."""
    return next((night for n in NIGHTS if (night := day - timedelta(days=n)) not in closed), None)


def days_covered(closed, today):
    """The days tonight's dough is for: usually the day after tomorrow. When the shop is closed on the
    night a day's dough is normally made, another night takes it over. `closed` holds closed dates."""
    if today in closed:
        return []
    days = [today + timedelta(days=n) for n in range(1, GOOD_FOR_DAYS + 1)]
    return [day for day in days if day not in closed and today == night_for(day, closed)]


def made_on(session, day):
    """Balls already made that night, by size."""
    made = dict.fromkeys(SIZES, 0)
    for batch in session.scalars(select(DoughBatch).where(DoughBatch.made_on == day)):
        made[batch.size] += batch.balls
    return made


@dataclass
class DoughPlan:
    usual_day: date      # the day after tomorrow, which tonight's dough is normally for
    days: list           # the days it is for: none if the shop is closed, two around a closed day
    closed: str | None   # why there's no dough to make, if a closed day is the reason
    why: list            # the forecast's reasons
    not_counted: list    # events the forecast leaves out
    balls: dict          # by size, for all of `days`
    made: dict           # already made tonight
    missing: list        # pies the forecast has too little history for
    weights: dict        # ounces per ball
    flour: Ingredient | None
    flour_need: Decimal  # for the balls still to make
    flour_have: Decimal | None  # None: never counted
    packs: int           # to order, after what's on the way

    @property
    def for_day(self):
        """The last day tonight's dough is for."""
        return self.days[-1] if self.days else self.usual_day

    @property
    def day_names(self):
        return " and ".join(f"{day:%A}" for day in self.days)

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
    usual_day = today + timedelta(days=DAYS_AHEAD)
    closed = closed_between(session, today - timedelta(days=2), today + timedelta(days=GOOD_FOR_DAYS))
    days = days_covered(closed, today)
    reason = None
    if not days:
        when = today if today in closed else usual_day
        reason = f"closed {when:%A} ({closed[when]})"
    expected = forecast(session, days, today)
    sizes = [result.sizes for result in expected.values()]

    def all_of(name):
        return list(dict.fromkeys(text for result in expected.values() for text in getattr(result, name)))
    flour = find_ingredient(session, FLOUR)
    plan = DoughPlan(
        usual_day=usual_day, days=days, closed=reason, why=all_of("why"), not_counted=all_of("not_counted"),
        balls={size: sum(each[size] for each in sizes) for size in SIZES}, made=made_on(session, today),
        missing=all_of("missing"),
        weights=ball_weights(session),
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
