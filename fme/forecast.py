"""Expected pies per menu item, and why.

With under 6 weeks of sales a pie's forecast is its average for that weekday. After that, the shop uses
the method that was off by the least in rolling 28-day tests, each forecast only from the sales before it:

    weekday   the average for that weekday, without event and deal days
    linear    v1's model: a straight line through weekdays and weekends
    boosting  gradient boosting, which also knows the weekday, events and deals

Each can forecast every pie by itself, or top-down: the shop's total, shared out to the pies that sell few.

An event only counts if the pie's past sales include one like it. Closed days are left out everywhere.
"""
import copy
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import ROUND_CEILING, Decimal
from functools import cached_property, lru_cache
from typing import NamedTuple

from sqlalchemy import select

from fme.costing import round_half_up
from fme.deals import deals_by_day
from fme.events import closed_between, events_between
from fme.models import FORECAST_METHODS, SIZES, DailySale, ForecastBacktest, MenuItem
from fme.shop import show_size

LEARNING_WEEKS = 6
TEST_DAYS = 28
TEST_PERIODS = 4
LOW_VOLUME = 5  # pies a day, on average over the last 28 days
LOOK_BACK = timedelta(days=730)
RUN_GOOD_FOR = timedelta(days=7)  # after this without a retrain, compare the models again
WORTH_SAYING = 5  # percent
METHOD_LABELS = {"weekday": "Weekday average", "linear": "Linear", "boosting": "Gradient boosting"}
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


class Choice(NamedTuple):
    method: str
    top_down: bool = False

    @property
    def label(self):
        return METHOD_LABELS[self.method] + (", top-down for small sellers" if self.top_down else "")


CHOICES = [Choice(method, top_down) for top_down in (False, True) for method in FORECAST_METHODS]  # simplest first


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
        return {size: round_up(round_half_up(value, 6)) for size, value in by_size(self.pies).items()}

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
    if method == "linear":  # imported here because scikit-learn takes 130 MB and half the start-up time
        from sklearn.linear_model import LinearRegression
        model = LinearRegression()
    else:
        from sklearn.ensemble import GradientBoostingRegressor
        model = GradientBoostingRegressor(n_estimators=150, max_depth=2, learning_rate=0.1, random_state=0)
    return model.fit(_table(method, rows), quantities)


def predict(model, method, row):
    return Decimal(str(round(max(0.0, float(model.predict(_table(method, [row]))[0])), 2)))


saved = {}  # predictions made ahead, by predict_once's arguments. Only the public demo fills it.


@lru_cache(maxsize=8192)  # a page that checks the last 7 days asks for 8 or more per pie, and a menu can have 90 pies
def predict_once(method, rows, quantities, row):
    """One prediction from a model that learned from `rows`. Kept longer than the model, which is much bigger."""
    known = saved.get((method, rows, quantities, row))
    return predict(fit(method, rows, quantities), method, row) if known is None else known


@lru_cache(maxsize=4096)
def shared(row):
    """The same object for equal rows, so the caches above don't each keep their own copy."""
    return row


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
        # Twice as far back as needed, for before().
        self.runs = [(run.trained_on, Choice(run.method, run.top_down)) for run in session.scalars(
            select(ForecastBacktest).where(
                ForecastBacktest.trained_on > today - 2 * RUN_GOOD_FOR, ForecastBacktest.trained_on <= today,
                ForecastBacktest.used, ForecastBacktest.periods > 0).order_by(ForecastBacktest.trained_on))]
        self.learning_weeks = LEARNING_WEEKS
        self._start()

    def _start(self):
        self._items, self._choice, self._total, self._shares = {}, None, None, None

    def before(self, day, choice=None):
        """This history as it stood that morning, without loading it again."""
        past = copy.copy(self)
        past.today = day
        past.sales = {key: {when: pies for when, pies in sold.items() if when < day}
                      for key, sold in self.sales.items()}
        past._start()
        past._choice = choice
        return past

    @property
    def choice(self):
        """The method this shop uses: from the last nightly retrain, or tested now."""
        if self._choice is None:
            self._choice = self._choose()
        return self._choice

    def _choose(self):
        if self.weeks < self.learning_weeks:
            return Choice("weekday")
        saved = [choice for day, choice in self.runs if self.today - RUN_GOOD_FOR < day <= self.today]
        return saved[-1] if saved else best(backtest(self))

    def item(self, item):
        if item.id not in self._items:
            self._items[item.id] = ItemHistory(self, self.sales.get(item.id, {}), item)
        return self._items[item.id]

    @property
    def total(self):
        """The whole shop as if it were one pie."""
        if self._total is None:
            sold = defaultdict(int)
            for item in self.menu:
                for day, pies in self.sales.get(item.id, {}).items():
                    sold[day] += pies
            self._total = ItemHistory(self, dict(sold))
        return self._total

    @property
    def shares(self):
        """{menu item id: its share of the shop's pies over the last 28 days}, for pies that sell few.

        A new pie's share is of the days since its first sale.
        """
        if self._shares is None:
            self._shares, first = {}, self.today - timedelta(days=TEST_DAYS)
            for item in self.menu:
                sold = {day: pies for day, pies in self.sales.get(item.id, {}).items() if day >= first}
                all_pies = sum(self.total.sold[day] for day in sold)
                if all_pies and Decimal(sum(sold.values())) / len(sold) < LOW_VOLUME:
                    self._shares[item.id] = Decimal(sum(sold.values())) / all_pies
        return self._shares

    def expect(self, item, day, without=(), choice=None):
        """One pie's sales that day, or None with too little history."""
        choice, each = choice or self.choice, self.item(item)
        if choice.top_down and item.id in self.shares and not each.deals_on(day):
            # Without the day's deals: those pies are extra, and none of them are this one.
            pies = self.total.expect(day, choice.method, {*without, "deal"})
            return None if pies is None else pies * self.shares[item.id]
        return each.expect(day, choice.method, without)

    def tested(self):
        """{day: (pies expected, pies sold)} for the last 4 weeks, learning only from the sales before them."""
        past, found = self.before(self.today - timedelta(days=TEST_DAYS), self.choice), {}
        past.learning_weeks = min(self.learning_weeks, past.weeks)
        for item in self.menu:
            if not past.item(item).days:
                continue
            for day, sold in self.item(item).sold.items():
                if day >= past.today:
                    pies, so_far = past.expect(item, day) or Decimal(0), found.get(day, (0, 0))
                    found[day] = so_far[0] + pies, so_far[1] + sold
        return found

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
    """One pie's past sales, or the whole shop's when `item` is None."""

    def __init__(self, history, sold, item=None):
        self.history, self.sold, self.menu_item = history, sold, item
        self.days = sorted(sold)
        self.groups = tuple(sorted(set().union(*(history.groups_on(day) for day in self.days))))
        self.deal_days = {day for day in self.days if self.deals_on(day)}
        self.ordinary = defaultdict(list)  # weekday -> pies, without events and deals
        for day in self.days:
            if day not in self.deal_days and not history.groups_on(day):
                self.ordinary[day.weekday()].append(sold[day])
        self._found = {}

    def deals_on(self, day):
        return self.history.item_deals(self.menu_item, day) if self.menu_item else self.history.deals.get(day, [])

    @cached_property
    def weeks(self):
        """Weeks since the first sale, not counting weeks where nothing was entered."""
        if not self.days:
            return 0
        entered = {((self.history.today - day).days - 1) // 7 for day in self.days}
        return min((self.history.today - self.days[0]).days // 7, len(entered))

    @property
    def method(self):
        return self._usable(self.history.choice.method)

    def _usable(self, method):
        """A pie that is new to the menu uses its weekday average, whatever the shop uses."""
        return "weekday" if self.weeks < self.history.learning_weeks else method

    def row(self, day, without=()):
        """`without` holds event groups, or "deal", to leave out."""
        groups = self.history.groups_on(day) - set(without)
        deal = "deal" not in without and bool(self.deals_on(day))
        return shared((day.weekday(), *(group in groups for group in self.groups), deal))

    @cached_property
    def _training(self):
        return tuple(self.row(day) for day in self.days), tuple(self.sold[day] for day in self.days)

    def usual(self, weekday):
        """Average pies on that weekday without an event or deal, or None."""
        sold = self.ordinary.get(weekday)
        return Decimal(sum(sold)) / len(sold) if sold else None

    def deal_ratio(self):
        """Sales on this pie's past deal days compared with the same weekdays without one."""
        pairs = [(self.sold[day], usual) for day in self.deal_days
                 if not self.history.groups_on(day) and (usual := self.usual(day.weekday()))]
        return Decimal(sum(sold for sold, _ in pairs)) / sum(usual for _, usual in pairs) if pairs else None

    def knows_deals(self, method):
        """The model has learned from this pie's own deals, so it doesn't need an estimate."""
        return self._usable(method) == "boosting" and bool(self.deal_days)

    def expect(self, day, method, without=()):
        """Pies on that day, or None with too little history."""
        method = self._usable(method)
        if method == "weekday" or not self.days:
            pies = self.usual(day.weekday())
        else:
            key = method, self.row(day, without)
            if key not in self._found:
                self._found[key] = predict_once(method, *self._training, key[1])
            pies = self._found[key]
        if pies and "deal" not in without and not self.knows_deals(method) and self.deals_on(day):
            pies *= self.history.lift() or 1
        return pies


# ---------- Choosing the shop's method ----------

@dataclass
class Backtest:
    """How far off a choice was, in pies a day. The size is what counts, because dough is made by size."""
    choice: Choice
    item_mae: Decimal
    size_mae: Decimal
    shop_mae: Decimal
    periods: int


def _average(misses):
    return sum(misses, Decimal(0)) / len(misses)


def periods_to_test(history):
    """[(history before it, its days with sales)] for up to 4 periods of 28 days, newest first.

    Each needs 6 weeks of sales before it. A shop too new for that gets its last 28 days, if it sold before them.
    """
    found = []
    for n in range(1, TEST_PERIODS + 1):
        past = history.before(history.today - timedelta(days=TEST_DAYS * n))
        if past.weeks < LEARNING_WEEKS:
            if found or not past.total.days:
                break
            past.learning_weeks = 0
        days = [day for day in history.total.days if past.today <= day < past.today + timedelta(days=TEST_DAYS)]
        if days:
            found.append((past, days))
        if not past.learning_weeks:
            break
    return found


def misses(history, past, days, choice):
    """(per pie, per size, whole shop): how far off each number was on `days`, forecast from `past`."""
    pies, sizes, shop = [], [], []
    menu = [item for item in history.menu if past.item(item).days]
    for day in days:
        off = defaultdict(Decimal)
        for item in menu:
            if day in history.item(item).sold:
                miss = (past.expect(item, day, choice=choice) or Decimal(0)) - history.item(item).sold[day]
                pies.append(abs(miss))
                off[item.recipe.size] += miss
        if off:
            sizes += [abs(miss) for miss in off.values()]
            shop.append(abs(sum(off.values())))
    return pies, sizes, shop


def worth_testing(periods):
    """Top-down only differs in a shop with small sellers."""
    return [choice for choice in CHOICES if not choice.top_down or any(past.shares for past, _ in periods)]


def score(history, periods, choices):
    """(per pie, per size, whole shop) average misses, with one choice for each period, or None without sales.

    Every score covers the same pies and days, whatever the choices, so scores can be compared.
    """
    parts = [misses(history, past, days, choice) for (past, days), choice in zip(periods, choices, strict=True)]
    kinds = [sum(kind, []) for kind in zip(*parts)]
    return tuple(_average(kind) for kind in kinds) if kinds and kinds[0] else None


def backtest(history):
    """A Backtest for every choice, or [] with too few sales to test."""
    periods = periods_to_test(history)
    return [Backtest(choice, *found, len(periods)) for choice in worth_testing(periods)
            if (found := score(history, periods, [choice] * len(periods)))]


def picks(periods):
    """What the shop would really have used in each period, chosen on its first morning."""
    return [Choice("weekday") if past.weeks < LEARNING_WEEKS else past.choice for past, _ in periods]


def pick_scores(history):
    """score() of those picks. The other rows know which method did best; this one couldn't."""
    periods = periods_to_test(history)
    return score(history, periods, picks(periods))


def best(tests):
    """The choice with the lowest miss per size. A tie goes to the simpler one, which comes first."""
    return min(tests, key=lambda test: test.size_mae).choice if tests else Choice("weekday")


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
        pies = history.expect(item, day)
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
        change = _change(result, {item: history.expect(item, day, {event.group}) for item in items})
        if change is None:
            result.not_counted.append(event.name)
        else:
            result.why.append(f"{change}: {event.name}" if change else f"{event.name}: about a usual day")
            if change:
                result.event_why.append(result.why[-1])
    for deal in history.deals.get(day, []):
        change = _change(result, {item: history.expect(item, day, {"deal"}) for item in items})
        if change is None:
            result.not_counted.append(deal.title)
            continue
        guessed = any(not items[item].knows_deals(history.choice.method) for item in items if history.item_deals(item, day))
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
    """Test every choice again and save the result, one row each. Runs every night."""
    history = History(session, today, today)
    history.runs = []
    if not history.total.days:
        return
    tests = [] if history.weeks < LEARNING_WEEKS else backtest(history)
    history._choice = best(tests)
    for run in session.scalars(select(ForecastBacktest).where(ForecastBacktest.trained_on == today)):
        session.delete(run)
    session.flush()
    pick = pick_scores(history) if tests else None
    for test in tests or [Backtest(history.choice, None, None, None, 0)]:  # still learning: nothing to test yet
        used, scores = test.choice == history.choice, {
            "item_mae": test.item_mae, "size_mae": test.size_mae, "shop_mae": test.shop_mae}
        if used and pick:
            scores |= dict(zip(("pick_item_mae", "pick_size_mae", "pick_shop_mae"), pick))
        session.add(ForecastBacktest(
            trained_on=today, method=test.choice.method, top_down=test.choice.top_down, periods=test.periods, used=used,
            **{name: None if mae is None else round_half_up(mae, 3) for name, mae in scores.items()}))
    session.flush()


def latest_tests(session):
    """[ForecastBacktest] from the last retrain, or [] if the shop was still learning."""
    newest = session.scalar(select(ForecastBacktest.trained_on).order_by(ForecastBacktest.trained_on.desc()).limit(1))
    return session.scalars(select(ForecastBacktest).where(
        ForecastBacktest.trained_on == newest, ForecastBacktest.periods > 0)
        .order_by(ForecastBacktest.id)).all() if newest else []
