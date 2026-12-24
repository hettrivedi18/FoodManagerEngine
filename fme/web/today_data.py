"""Everything on the Today page that comes from the shop's data. The rest is in sample_data.py."""
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select

from fme.complaints import repeats
from fme.costing import round_half_up
from fme.dough import dough_plan, freshness, open_batches
from fme.forecast import forecast
from fme.goals import results
from fme.inventory import cheese_check, shortages
from fme.models import DailySale, Event
from fme.schedule import JOB_LABELS, working_now
from fme.shop import now_utc, shop_now, show_clock, to_local
from fme.web.forms import show_day, show_quantity

SOLD_DAYS, COMING_DAYS = 6, 4


def today(session):
    now = shop_now(session)
    day = now.date()
    plan = dough_plan(session, day)
    return {
        "greeting": "morning" if now.hour < 12 else "afternoon" if now.hour < 17 else "evening",
        "date": f"{day:%A, %B} {day.day}",
        "dough": plan,
        "brief": brief(session, day, plan),
        "goals": [goal_tile(result) for result in results(session, day)],
        "yesterday": show_day(day - timedelta(days=1)),
        "sales": sales_chart(session, day),
        "cheese": cheese_check(session, day),
        "crew": crew(session),
    }


def crew(session):
    """Who is on shift now, from the published schedule."""
    return [{"name": name, "job": JOB_LABELS[shift.job],
             "time": f"{show_clock(to_local(session, shift.starts_at))} – "
                     f"{show_clock(to_local(session, shift.ends_at))}"}
            for name, shift in working_now(session, now_utc())]


def brief(session, day, plan):
    """Lines that need the manager. `add` is (ingredient id, packs) for an Add to order button."""
    items = []
    for short in shortages(session, day, plan.for_day):
        items.append({
            "tone": "tomato", "title": f"{short.ingredient.name} is short for {plan.for_day:%A}.",
            "text": f"{show_quantity(short.have)} {short.ingredient.unit} on hand, "
                    f"{show_quantity(short.need)} {short.ingredient.unit} needed.".replace(" each", ""),
            "action": "Add to order", "add": (short.ingredient.id, short.packs)})
    batches = [(batch, freshness(batch, day)) for batch in open_batches(session)]
    for state, tone, text in (("old", "tomato", "Toss them, or mark them used."),
                              ("today", "saffron", "Use them first today.")):
        balls = sum(batch.balls_left for batch, now in batches if now == state)
        if balls:
            what = "are past 3 days" if state == "old" else "expire today"
            items.append({"tone": tone, "title": f"{balls} dough balls {what}.", "text": text,
                          "action": "See dough", "section": "dough"})
    make = " + ".join(f"{count} {size}" for size, count in plan.to_make.items() if count)
    if make:
        items.append({"tone": "basil", "title": f"Make {make} dough balls tonight", "text": f"for {plan.for_day:%A}.",
                      "action": "See dough plan", "section": "dough"})
    for count, label, pattern in repeats(session, day):
        items.append({"tone": "lake", "title": f'{count} "{label.lower()}" complaints this week' + ("," if pattern else "."),
                      "text": f"{pattern}." if pattern else "", "action": "View complaints", "section": "complaints"})
    return items


def goal_tile(result):
    """`fill` and `mark` are where the result and the goal sit on the bar, in percent."""
    def show(value):
        return f"{show_quantity(value)}%" if result.percent else f"${show_quantity(value, 0)}"

    goal = result.goal
    tile = {"name": result.name, "why": result.why, "hit": result.hit,
            "goal": show(goal.target) + ("" if result.higher_is_better else " or less"),
            "period": "last 7 days" if goal.period == "week" else "yesterday"}
    if result.value is None:
        return tile
    top = max(result.value, goal.target, Decimal(1)) * Decimal("1.1")
    if not result.hit:
        amount = f"{show_quantity(result.miss_by)} pt" if result.percent else show(result.miss_by)
        tile["miss"] = f"{amount} {'under' if result.higher_is_better else 'over'}"
    return {**tile, "value": show(result.value), "fill": int(result.value / top * 100),
            "mark": int(goal.target / top * 100)}


def sales_chart(session, day):
    first = day - timedelta(days=SOLD_DAYS)
    sold = dict(session.execute(
        select(DailySale.sold_on, func.sum(DailySale.quantity))
        .where(DailySale.sold_on >= first, DailySale.sold_on < day).group_by(DailySale.sold_on)).all())
    coming = [day + timedelta(days=n) for n in range(COMING_DAYS + 1)]
    expected = {when: result.total for when, result in forecast(session, coming, day).items() if result.pies}
    days = [{"day": f"{when:%a}", "pies": sold[when], "forecast": False} for when in sorted(sold)]
    days += [{"day": f"{when:%a}", "pies": pies, "forecast": True, **({"tag": "Today"} if when == day else {})}
             for when, pies in expected.items()]
    events = session.scalars(select(Event.name).where(
        Event.event_date.between(day, coming[-1])).order_by(Event.event_date)).all()
    best = max(expected, key=expected.get) if expected else None
    return {"days": days, "best": best, "best_pies": expected.get(best), "events": events}


def whole_dollars(amount):
    return f"${show_quantity(abs(round_half_up(amount, 0)), 0)}"
