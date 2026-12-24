"""Expected pies: the average of the last 4 same weekdays, per pie.

Days with an event or a deal are left out of the average, and nothing is added
for coming ones. Phase F replaces this with a forecast that knows about them.
"""
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import ROUND_CEILING, Decimal

from sqlalchemy import select

from fme.models import SIZES, DailySale, Deal, Event, MenuItem

WEEKS = 4
LOOK_BACK = timedelta(weeks=10)  # older sales say little about next week


def round_up(value):
    return int(value.to_integral_value(rounding=ROUND_CEILING))


@dataclass
class Forecast:
    pies: dict = field(default_factory=dict)     # MenuItem -> average, unrounded
    missing: list = field(default_factory=list)  # names of pies with too little history

    @property
    def sizes(self):
        """Whole pies by size, rounded up."""
        return {
            size: round_up(sum((n for item, n in self.pies.items() if item.recipe.size == size), Decimal(0)))
            for size in SIZES
        }

    @property
    def total(self):
        return sum(self.sizes.values())


def unusual_days(session, first, last):
    """Days in the range that had an event or a deal."""
    days = set(session.scalars(select(Event.event_date).where(Event.event_date.between(first, last))))
    deals = session.scalars(select(Deal).where(
        Deal.status != "draft", Deal.starts_on <= last, Deal.ends_on >= first))
    for deal in deals:
        day, end = max(deal.starts_on, first), min(deal.ends_on, last)
        while day <= end:
            if day.weekday() in deal.weekdays:
                days.add(day)
            day += timedelta(days=1)
    return days


def forecast(session, days, today):
    """{day: Forecast}, from sales before `today`."""
    first, last = today - LOOK_BACK, today - timedelta(days=1)
    skip = unusual_days(session, first, last)
    menu = session.scalars(select(MenuItem).where(MenuItem.active).order_by(MenuItem.id)).all()
    history = {}
    sales = session.scalars(
        select(DailySale).where(DailySale.sold_on.between(first, last)).order_by(DailySale.sold_on.desc()))
    for sale in sales:
        if sale.sold_on not in skip:
            history.setdefault((sale.menu_item_id, sale.sold_on.weekday()), []).append(sale.quantity)

    found = {}
    for day in days:
        found[day] = result = Forecast()
        for item in menu:
            recent = history.get((item.id, day.weekday()), [])[:WEEKS]
            if len(recent) == WEEKS:
                result.pies[item] = Decimal(sum(recent)) / WEEKS
            else:
                result.missing.append(item.name)
    return found
