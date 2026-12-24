"""Expected pies per menu item, and why.

With under 6 weeks of sales a pie's forecast is its average for that weekday. After that, two models are
compared on the last 4 weeks, which they haven't seen, and the one that is off by less is used:

    linear    v1's model: a straight line through weekdays and weekends
    boosting  gradient boosting, which also knows the weekday, events and deals

An event only counts if the pie's past sales include one like it. Closed days are left out everywhere.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import ROUND_CEILING, Decimal
from functools import lru_cache

from sklearn.ensemble import GradientBoostingRegressor
from sklearn.linear_model import LinearRegression
from sqlalchemy import select

from fme.costing import round_half_up
from fme.deals import deals_by_day
from fme.events import closed_between, events_between
from fme.models import SIZES, DailySale, ForecastRun, MenuItem
from fme.shop import show_size

LEARNING_WEEKS = 6
TEST_DAYS = 28
LOOK_BACK = timedelta(days=730)
RUN_GOOD_FOR = timedelta(days=7)  # after this without a retrain, compare the models again
WORTH_SAYING = 5  # percent
METHOD_LABELS = {"weekday": "Weekday average", "linear": "Linear", "boosting": "Gradient boosting"}
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def round_up(value):
    return int(value.to_integral_value(rounding=ROUND_CEILING))


@dataclass
class Forecast:
    pies: dict = field(default_factory=dict)         # MenuItem -> expected pies, to 2 places
    missing: list = field(default_factory=list)      # names of pies with too little history
    why: list = field(default_factory=list)          # reasons, most important first
    not_counted: list = field(default_factory=list)  # events and deals the numbers leave out
    closed: str | None = None                        # why the shop is closed that day
    event_why: list = field(default_factory=list)    # the reasons that are events with a real change

    @property
    def sizes(self):
        """Whole pies by size, rounded up."""
        return {size: round_up(value) for size, value in by_size(self.pies).items()}

    @property
    def total(self):
        return sum(self.sizes.values())


def by_size(pies):
    return {size: sum((n for item, n in pies.items() if item.recipe.size == size), Decimal(0)) for size in SIZES}


# ---------- The models. These see only numbers, so they can be cached and tested alone. ----------

# A row is (weekday, event and deal flags...). `quantities` are the pies sold on each row's day.

def _table(method, rows):
    if method == "linear":
        return [[row[0] >= 5] for row in rows]
    return [[row[0] == day for day in range(7)] + list(row[1:]) for row in rows]


@lru_cache(maxsize=1024)
def fit(method, rows, quantities):
    model = LinearRegression() if method == "linear" else \
        GradientBoostingRegressor(n_estimators=150, max_depth=2, learning_rate=0.1, random_state=0)
    return model.fit(_table(method, rows), quantities)


def predict(model, method, row):
    return Decimal(str(round(max(0.0, float(model.predict(_table(method, [row]))[0])), 2)))


@lru_cache(maxsize=8192)  # a page that checks the last 7 days asks for 8 or more per pie, and a menu can have 90 pies
def predict_once(method, rows, quantities, row):
    """One prediction from a model that learned from `rows`. Kept longer than the model, which is much bigger."""
    return predict(fit(method, rows, quantities), method, row)


@lru_cache(maxsize=4096)
def shared(row):
    """The same object for equal rows, so the caches above don't each keep their own copy."""
    return row


@lru_cache(maxsize=2048)
def compare(rows, quantities, first_test):
    """{method: average pies a day it was off by}. Learns from rows before `first_test`, tested on the rest."""
    found = {}
    for method in ("linear", "boosting"):
        model = fit(method, rows[:first_test], quantities[:first_test])
        off = [abs(predict(model, method, row) - sold)
               for row, sold in zip(rows[first_test:], quantities[first_test:])]
        found[method] = round_half_up(sum(off, Decimal(0)) / len(off), 2)
    return found


# ---------- One shop's history ----------

class History:
    """Past sales, events and deals, loaded once for a set of days."""

    def __init__(self, session, today, last_day):
        self.today, first, yesterday = today, today - LOOK_BACK, today - timedelta(days=1)
        last = max(last_day, yesterday)
        self.closed = closed_between(session, first, last)
        self.events = events_between(session, first, last)
        self.deals = deals_by_day(session, first, last)
        self.menu = session.scalars(select(MenuItem).where(MenuItem.active).order_by(MenuItem.id)).all()
        self.sales = defaultdict(dict)
        for sale in session.scalars(select(DailySale).where(
                DailySale.sold_on.between(first, yesterday)).order_by(DailySale.sold_on)):
            if sale.sold_on not in self.closed:
                self.sales[sale.menu_item_id][sale.sold_on] = sale.quantity
        self.runs = {run.menu_item_id: run for run in session.scalars(
            select(ForecastRun).where(ForecastRun.trained_on > today - RUN_GOOD_FOR, ForecastRun.trained_on <= today)
            .order_by(ForecastRun.trained_on))}
        self._items = {}

    def item(self, item):
        if item.id not in self._items:
            self._items[item.id] = ItemHistory(self, item)
        return self._items[item.id]

    def groups_on(self, day):
        return {event.group for event in self.events.get(day, [])}

    def item_deals(self, item, day):
        return [deal for deal in self.deals.get(day, [])
                if any(line["menu_item_id"] == item.id for line in deal.items)]

    @property
    def weeks(self):
        """Full weeks of sales, for "Learning: X of 6 weeks"."""
        return max((self.item(item).weeks for item in self.menu), default=0)

    def lift(self):
        """Average change on past deal days, over the shop's pies, or None without a past deal."""
        ratios = [ratio for item in self.menu if (ratio := self.item(item).deal_ratio())]
        return sum(ratios) / len(ratios) if ratios else None


class ItemHistory:
    def __init__(self, history, item):
        self.history, self.menu_item = history, item
        self.sold = history.sales.get(item.id, {})
        self.days = sorted(self.sold)
        self.groups = tuple(sorted(set().union(*(history.groups_on(day) for day in self.days))))
        self.deal_days = {day for day in self.days if history.item_deals(item, day)}
        self.ordinary = defaultdict(list)  # weekday -> pies, without events and deals
        for day in self.days:
            if day not in self.deal_days and not history.groups_on(day):
                self.ordinary[day.weekday()].append(self.sold[day])
        self.method = self._method()

    @property
    def weeks(self):
        """Weeks since the first sale, not counting weeks where nothing was entered."""
        if not self.days:
            return 0
        entered = {((self.history.today - day).days - 1) // 7 for day in self.days}
        return min((self.history.today - self.days[0]).days // 7, len(entered))

    def _method(self):
        if self.weeks < LEARNING_WEEKS:
            return "weekday"
        run = self.history.runs.get(self.menu_item.id)
        if run and run.method != "weekday":
            return run.method
        maes = self.maes()
        return min(("boosting", "linear"), key=maes.get) if maes else "weekday"

    def row(self, day, without=()):
        """`without` holds event groups, or "deal", to leave out."""
        groups = self.history.groups_on(day) - set(without)
        deal = "deal" not in without and bool(self.history.item_deals(self.menu_item, day))
        return shared((day.weekday(), *(group in groups for group in self.groups), deal))

    def _training(self):
        return tuple(self.row(day) for day in self.days), tuple(self.sold[day] for day in self.days)

    def maes(self):
        """None if there aren't sales both in the last 4 weeks and before them."""
        first_test = sum(day < self.history.today - timedelta(days=TEST_DAYS) for day in self.days)
        if self.weeks < LEARNING_WEEKS or not 0 < first_test < len(self.days):
            return None
        return compare(*self._training(), first_test)

    def tested(self):
        """{day: pies expected} for the last 4 weeks, from a model that learned only from the sales before them."""
        first_test = sum(day < self.history.today - timedelta(days=TEST_DAYS) for day in self.days)
        if self.method == "weekday" or not first_test:
            return {}
        rows, pies = self._training()
        fitted = fit(self.method, rows[:first_test], pies[:first_test])
        return {day: predict(fitted, self.method, row)
                for day, row in zip(self.days[first_test:], rows[first_test:])}

    def usual(self, weekday):
        """Average pies on that weekday without an event or deal, or None."""
        sold = self.ordinary.get(weekday)
        return Decimal(sum(sold)) / len(sold) if sold else None

    def deal_ratio(self):
        """Sales on this pie's past deal days compared with the same weekdays without one."""
        pairs = [(self.sold[day], usual) for day in self.deal_days
                 if not self.history.groups_on(day) and (usual := self.usual(day.weekday()))]
        return Decimal(sum(sold for sold, _ in pairs)) / sum(usual for _, usual in pairs) if pairs else None

    @property
    def knows_deals(self):
        """The model has learned from this pie's own deals, so it doesn't need an estimate."""
        return self.method == "boosting" and bool(self.deal_days)

    def expect(self, day, without=()):
        """Pies on that day, or None with too little history."""
        if self.method == "weekday":
            pies = self.usual(day.weekday())
        else:
            pies = predict_once(self.method, *self._training(), self.row(day, without))
        if pies and "deal" not in without and not self.knows_deals and self.history.item_deals(self.menu_item, day):
            pies *= self.history.lift() or 1
        return pies


# ---------- The forecast ----------

def forecast(session, days, today):
    """{day: Forecast}, from sales before `today`."""
    if not days:
        return {}
    return forecast_days(History(session, today, max(days)), days)


def forecast_days(history, days):
    return {day: _forecast_day(history, day) for day in days}


def _forecast_day(history, day):
    if day in history.closed:
        return Forecast(closed=history.closed[day])
    result = Forecast()
    for item in history.menu:
        pies = history.item(item).expect(day)
        if pies is None:
            result.missing.append(item.name)
        else:
            result.pies[item] = pies
    if result.pies:
        _explain(history, day, result)
    return result


def _change(result, without):
    """'+49% large pies, +15% medium pies', '' if nothing changes much, or None if nothing changes at all."""
    before, after = by_size(without), by_size(result.pies)
    if before == after:
        return None
    changes = {size: int(round_half_up((after[size] / before[size] - 1) * 100, 0)) for size in SIZES if before[size]}
    if len(changes) > 1 and len(set(changes.values())) == 1:
        changes = {"": next(iter(changes.values()))}
    return ", ".join(f"{change:+d}%{' ' if size else ''}{show_size(size)} pies" for size, change in changes.items()
                     if abs(change) >= WORTH_SAYING)


def _explain(history, day, result):
    items = {item: history.item(item) for item in result.pies}
    for event in history.events.get(day, []):
        change = _change(result, {item: each.expect(day, {event.group}) for item, each in items.items()})
        if change is None:
            result.not_counted.append(event.name)
        else:
            result.why.append(f"{change}: {event.name}" if change else f"{event.name}: about a usual day")
            if change:
                result.event_why.append(result.why[-1])
    for deal in history.deals.get(day, []):
        change = _change(result, {item: each.expect(day, {"deal"}) for item, each in items.items()})
        if change is None:
            result.not_counted.append(deal.title)
            continue
        guessed = any(not items[item].knows_deals for item in items if history.item_deals(item, day))
        result.why.append((f"{change}: {deal.title}" if change else f"{deal.title}: about a usual day")
                          + (" (an estimate from your past deals)" if guessed else ""))
    result.why.append(_weekday_reason(items, day))


def _weekday_reason(items, day):
    """How this weekday compares with the average day."""
    usual = [sum((each.usual(weekday) or 0 for each in items.values()), Decimal(0)) for weekday in range(7)]
    open_days, name = [pies for pies in usual if pies], WEEKDAYS[day.weekday()]
    if not usual[day.weekday()] or len(open_days) < 2:
        return f"Based on past {name}s"
    change = int(round_half_up((usual[day.weekday()] / (sum(open_days) / len(open_days)) - 1) * 100, 0))
    if abs(change) < WORTH_SAYING:
        return f"{name}s are close to your average day"
    return f"{name}s run {abs(change)}% {'above' if change > 0 else 'below'} your average day"


def learning(session, today):
    """Weeks of sales so far while under 6, otherwise None."""
    weeks = History(session, today, today).weeks
    return weeks if weeks < LEARNING_WEEKS else None


def retrain(session, today):
    """Compare the models again and save the result, one row per pie. Runs every night."""
    history = History(session, today, today)
    history.runs = {}
    saved = {run.menu_item_id: run for run in session.scalars(
        select(ForecastRun).where(ForecastRun.trained_on == today))}
    for item in history.menu:
        each = history.item(item)
        if not each.days:
            continue
        run = saved.get(item.id) or ForecastRun(menu_item_id=item.id, trained_on=today)
        maes = each.maes() or {}
        run.days, run.method = len(each.days), each.method
        run.linear_mae, run.boosting_mae = maes.get("linear"), maes.get("boosting")
        session.add(run)
    session.flush()


def latest_runs(session):
    """[(menu item, ForecastRun)] from the last retrain."""
    newest = session.scalar(select(ForecastRun.trained_on).order_by(ForecastRun.trained_on.desc()).limit(1))
    return session.execute(
        select(MenuItem, ForecastRun).join(MenuItem, MenuItem.id == ForecastRun.menu_item_id)
        .where(ForecastRun.trained_on == newest).order_by(MenuItem.id)).all() if newest else []
