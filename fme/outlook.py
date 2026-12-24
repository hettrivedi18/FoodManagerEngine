"""The Forecast tab: what a day or a week should bring, and how close past forecasts were.

Every number of pies comes from fme/forecast.py. This adds dollars, a range, the kitchen and staff.
"""
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import ROUND_CEILING, Decimal

from fme import staffing
from fme.costing import FLOUR, exact_cost, round_half_up
from fme.deals import deal_share, expected_discount
from fme.dough import ball_weights, days_covered, flour_needed, made_on, night_for
from fme.forecast import LEARNING_WEEKS, History, forecast_days, round_up
from fme.goals import food_cost_percent, sales_dollars
from fme.inventory import compare_stock, find_ingredient, needs_through, pie_needs
from fme.models import SIZES
from fme.shop import Problem, show_day

DAYS_AHEAD = 14
WEEK = 7
LAST_YEAR = 364  # 52 weeks, so weekdays line up
RANGE_COVERS = Decimal("0.8")  # of the last 4 weeks' days
MIN_TESTED = 7  # days, before a range means anything


def allowed_days(today):
    return (f"You can forecast up to {DAYS_AHEAD} days ahead: "
            f"{show_day(today)} – {show_day(today + timedelta(days=DAYS_AHEAD))}.")


def check_day(day, today):
    if not today <= day <= today + timedelta(days=DAYS_AHEAD):
        raise Problem(allowed_days(today))


def trained_on(session, today):
    """(days with sales, the first, the last), or None without sales."""
    history = History(session, today, today)
    days = sorted(set().union(*(history.item(item).days for item in history.menu)))
    return (len(days), days[0], days[-1]) if days else None


# ---------- Range ----------

def usual_miss(history):
    """The share of the forecast that 80% of the last 4 weeks' days stayed within, or None."""
    expected, sold = {}, {}
    for item in history.menu:
        each = history.item(item)
        for day, pies in each.tested().items():
            expected[day] = expected.get(day, 0) + pies
            sold[day] = sold.get(day, 0) + each.sold[day]
    misses = sorted(abs(sold[day] - pies) / pies for day, pies in expected.items() if pies)
    if len(misses) < MIN_TESTED:
        return None
    return misses[int((len(misses) * RANGE_COVERS).to_integral_value(ROUND_CEILING)) - 1]


def _ordinary_totals(history, weekday):
    """The shop's pies on each past day like it, without events and deals."""
    totals = {}
    for item in history.menu:
        for day, pies in history.sales.get(item.id, {}).items():
            if day.weekday() == weekday and not history.groups_on(day) and not history.deals.get(day):
                totals[day] = totals.get(day, 0) + pies
    return list(totals.values())


def pies_range(history, day, total, miss):
    """(low, high), or None with too little to go on."""
    if history.weeks < LEARNING_WEEKS:
        past = _ordinary_totals(history, day.weekday())
        return (min(*past, total), max(*past, total)) if len(past) > 1 else None
    if miss is None:
        return None
    return max(0, int(total * (1 - miss))), round_up(total * (1 + miss))


# ---------- A day ----------

@dataclass
class Money:
    sales: Decimal
    cost: Decimal
    food_cost: Decimal | None  # percent
    full_price: list           # deals counted at menu prices, because no past deal shows how many people take one


def money(session, day_deals, pies, share):
    """`pies` maps menu item to pies expected."""
    discount = Decimal(0) if share is None else expected_discount(session, day_deals, pies, share)
    return Money(sales_dollars(pies.items(), discount),
                 sum((exact_cost(item.recipe) * count for item, count in pies.items()), Decimal(0)),
                 food_cost_percent(pies.items(), discount),
                 [deal.title for deal in day_deals] if share is None else [])


@dataclass
class Day:
    day: object
    expected: object          # the Forecast
    events: list
    money: Money | None = None
    range: tuple | None = None
    items: list = field(default_factory=list)   # [(menu item, whole pies)]
    night: object = None      # when its dough is made
    flour_lb: int = 0
    weights: dict = field(default_factory=dict)  # ounces per dough ball, for the sizes the shop makes
    needs: dict = field(default_factory=dict)   # {ingredient: amount}
    staff: list = field(default_factory=list)   # [Suggestion]


def _day(session, history, day, expected, share, miss):
    found = Day(day, expected, history.events.get(day, []))
    if expected.pies:
        found.money = money(session, history.deals.get(day, []), expected.pies, share)
        found.range = pies_range(history, day, expected.total, miss)
    return found


def day_outlook(session, day, today):
    check_day(day, today)
    history = History(session, today, day)
    expected = forecast_days(history, [day])[day]
    found = _day(session, history, day, expected, deal_share(session, today), usual_miss(history))
    if expected.pies:
        found.items = [(item, int(round_half_up(pies, 0))) for item, pies in expected.pies.items()]
        found.night = night_for(day, history.closed)
        found.weights = ball_weights(session)
        found.flour_lb = round_up(flour_needed(expected.sizes, found.weights))
        found.needs = {ingredient: amount for ingredient, amount in pie_needs(session, [expected]).items() if amount}
        found.staff = staffing.suggestions(session, [day], today).get(day, (None, []))[1]
    return found


# ---------- A week ----------

@dataclass
class Comparison:
    """Forecast against pies sold on the same weekdays, over the days that have both."""
    days: int
    expected: int
    sold: int

    @property
    def percent(self):
        return int(round_half_up((Decimal(self.expected) / self.sold - 1) * 100, 0))


@dataclass
class Week:
    days: list
    pies: int
    sales: Decimal
    food_cost: Decimal | None
    busiest: Day | None
    slowest: Day | None
    last_week: Comparison | None
    last_year: Comparison | None
    needs: list  # [Need], flour first
    full_price: list

    @property
    def open_days(self):
        return [day for day in self.days if day.expected.pies]


def _sold_on(history, day):
    """All pies sold that day, or None if nothing was entered."""
    sold = [by_day[day] for by_day in history.sales.values() if day in by_day]
    return sum(sold) if sold else None


def _against(history, days, back):
    pairs = [(day.expected.total, sold) for day in days if day.expected.pies
             and (sold := _sold_on(history, day.day - timedelta(days=back))) is not None]
    sold = sum(sold for _, sold in pairs)
    return Comparison(len(pairs), sum(pies for pies, _ in pairs), sold) if sold else None


def flour_for_week(session, history, today):
    """Flour for the dough made tonight and the 6 nights after, less what's already made tonight."""
    flour = find_ingredient(session, FLOUR)
    if flour is None:
        return None
    weights, need = ball_weights(session), Decimal(0)
    for n in range(WEEK):
        night = today + timedelta(days=n)
        results = forecast_days(history, days_covered(history.closed, night)).values()
        made = made_on(session, today) if n == 0 else dict.fromkeys(SIZES, 0)
        balls = {size: max(0, sum(result.sizes[size] for result in results) - made[size]) for size in SIZES}
        need += flour_needed(balls, weights)
    return compare_stock(session, flour, need, today)


def week_outlook(session, today):
    """Today and the 6 days after, so the same weekdays of last week are all over."""
    days = [today + timedelta(days=n) for n in range(WEEK)]
    history = History(session, today, days[-1] + timedelta(days=3))  # dough is made up to 3 days ahead
    share, miss = deal_share(session, today), usual_miss(history)
    found = [_day(session, history, day, expected, share, miss)
             for day, expected in forecast_days(history, days).items()]
    busy = [day for day in found if day.expected.pies]
    sales = sum((day.money.sales for day in busy), Decimal(0))
    cost = sum((day.money.cost for day in busy), Decimal(0))
    flour = flour_for_week(session, history, today)
    needs = [need for need in needs_through(session, today, days[-1]) if need.need]
    return Week(
        days=found, pies=sum(day.expected.total for day in busy), sales=sales,
        food_cost=round_half_up(cost / sales * 100, 1) if sales else None,
        busiest=max(busy, key=lambda day: day.expected.total, default=None),
        slowest=min(busy, key=lambda day: day.expected.total, default=None),
        last_week=_against(history, found, WEEK), last_year=_against(history, found, LAST_YEAR),
        needs=([flour] if flour and flour.need else []) + needs,
        full_price=list(dict.fromkeys(title for day in busy for title in day.money.full_price)))


# ---------- Accuracy ----------

@dataclass
class Accuracy:
    days: list  # [(day, forecast pies, pies sold)]

    @property
    def percent(self):
        sold = sum(sold for *_, sold in self.days)
        missed = sum(abs(expected - sold) for _, expected, sold in self.days)
        return max(0, int(round_half_up(100 - Decimal(missed) / sold * 100, 0))) if sold else 0


def accuracy(session, today):
    """The last 7 days, each forecast again from only the sales before it. None if there's nothing to compare."""
    actual, found = History(session, today, today), []
    for n in range(WEEK, 0, -1):
        day = today - timedelta(days=n)
        if day in actual.closed or _sold_on(actual, day) is None:
            continue
        expected = forecast_days(History(session, day, day), [day])[day]
        sold = [actual.sales[item.id].get(day) for item in expected.pies]
        if expected.pies and None not in sold:
            found.append((day, expected.total, sum(sold)))
    return Accuracy(found) if found else None


def show_span(first, last):
    """Sep 1 – Dec 21, with years when they differ."""
    if first.year == last.year:
        return f"{first:%b} {first.day} – {last:%b} {last.day}"
    return f"{first:%b} {first.day}, {first.year} – {last:%b} {last.day}, {last.year}"
