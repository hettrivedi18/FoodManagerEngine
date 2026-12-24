"""Everything on the Today page."""
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select

from fme.costing import round_half_up
from fme.deals import live_deals, orders_sold, profit
from fme.dough import dough_plan
from fme.forecast import LEARNING_WEEKS, forecast, learning
from fme.goals import results
from fme.inventory import cheese_check
from fme.models import DailySale
from fme.morning import checks, compare, find_brief
from fme.schedule import JOB_LABELS, working_now
from fme.shop import now_utc, shop_now, show_clock, to_local
from fme.web.forms import show_day, show_quantity

SOLD_DAYS, COMING_DAYS = 6, 4


def today(session):
    now = shop_now(session)
    day = now.date()
    return {
        "greeting": "morning" if now.hour < 12 else "afternoon" if now.hour < 17 else "evening",
        "date": f"{day:%A, %B} {day.day}",
        "dough": dough_plan(session, day),
        "brief": brief(session, day),
        "deal": live_deal(session, day),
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
            for name, shift in working_now(session, now_utc(session))]


def brief(session, day):
    """The saved Morning Brief with what changed since, or a live preview before the check has run."""
    saved, now = find_brief(session, day), checks(session, day)
    if saved is None:
        return {"lines": [{**entry, "state": ""} for entry in now], "checked": None, "left": len(now)}
    lines = compare(saved.lines, now)
    return {"lines": lines, "checked": to_local(session, saved.created_at),
            "left": sum(entry["state"] != "done" for entry in lines)}


def live_deal(session, day):
    """The live deal that ends first, for the tile."""
    deals = live_deals(session, day)
    if not deals:
        return None
    first = deals[0]
    return {"id": first.id, "title": first.title, "ends": first.ends_on, "check": profit(session, first),
            "sold": orders_sold(session, first, day - timedelta(days=6), day), "others": len(deals) - 1}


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
    results = forecast(session, coming, day)
    expected = {when: result.total for when, result in results.items() if result.pies}
    days = [{"day": f"{when:%a}", "pies": sold[when], "forecast": False} for when in sorted(sold)]
    days += [{"day": f"{when:%a}", "pies": pies, "forecast": True, **({"tag": "Today"} if when == day else {})}
             for when, pies in expected.items()]
    best = max(expected, key=expected.get) if expected else None
    return {"days": days, "best": best, "best_pies": expected.get(best),
            "why": results[best].why if best else [],
            "not_counted": list(dict.fromkeys(name for result in results.values() for name in result.not_counted)),
            "closed": [when for when, result in results.items() if result.closed],
            "learning": learning(session, day), "needed_weeks": LEARNING_WEEKS}


def whole_dollars(amount):
    return f"${show_quantity(abs(round_half_up(amount, 0)), 0)}"
