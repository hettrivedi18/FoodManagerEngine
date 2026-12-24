"""Holidays, games and other events, and the days the shop is closed.

NY holidays come from the `holidays` library and aren't stored. Managers add the rest.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache

import holidays
from sqlalchemy import func, select

from fme.models import ClosedDay, DailySale, Event, RestaurantSettings
from fme.shop import Problem

KIND_LABELS = {"holiday": "Holiday", "game": "Bills home game", "super_bowl": "Super Bowl", "custom": "Other event"}
HOLIDAYS_FOR = timedelta(days=365)  # one answer about closed holidays covers a year
ASK_AGAIN = timedelta(days=30)      # before it runs out, so the forecast never reaches an unanswered holiday
NOT_FOR_PIZZA = {"Groundhog Day", "Susan B. Anthony Day"}


@dataclass(frozen=True)
class Happening:
    day: date
    name: str
    group: str            # days in the same group are expected to sell alike
    kind: str
    id: int | None = None  # only for events the manager added


@lru_cache(maxsize=32)
def ny_holidays(year):
    """{date: names}: NY public holidays, and days like Halloween that people celebrate anyway."""
    found = defaultdict(list)
    for category in (holidays.PUBLIC, holidays.UNOFFICIAL):
        for day, names in holidays.US(subdiv="NY", years=year, observed=False, categories=category).items():
            for name in names.split("; "):  # two holidays can share a day
                if name not in NOT_FOR_PIZZA and name not in found[day]:
                    found[day].append(name)
    return {day: names for day, names in found.items() if names}


def _group(event):
    """All home games are alike. Everything else is only like itself."""
    if event.kind == "game":
        return "super_bowl" if event.name.lower().startswith("super bowl") else "game"
    return event.name.lower()


def events_between(session, first, last):
    """{date: [Happening]} for both days and everything between."""
    found = defaultdict(list)
    for year in range(first.year, last.year + 1):
        for day, names in ny_holidays(year).items():
            if first <= day <= last:
                found[day] += [Happening(day, name, name.lower(), "holiday") for name in names]
    for event in session.scalars(select(Event).where(Event.event_date.between(first, last)).order_by(Event.id)):
        if event.kind == "holiday" and event.event_date in found:
            continue  # saved before the library supplied holidays
        kind = "super_bowl" if _group(event) == "super_bowl" else event.kind
        found[event.event_date].append(Happening(event.event_date, event.name, _group(event), kind, event.id))
    return dict(sorted(found.items()))


def closed_between(session, first, last):
    """{date: reason}"""
    return {row.day: row.reason for row in session.scalars(
        select(ClosedDay).where(ClosedDay.day.between(first, last)).order_by(ClosedDay.day))}


def add_event(session, kind, name, day):
    if kind not in ("game", "super_bowl", "custom"):
        raise Problem("Choose what kind of event it is.")
    if kind == "super_bowl":
        name = "Super Bowl"
    elif not name:
        raise Problem("Enter a name for the event.")
    if session.scalar(select(Event.id).where(Event.event_date == day, func.lower(Event.name) == name.lower())):
        raise Problem("That event is already on that day.")
    session.add(Event(name=name, kind="custom" if kind == "custom" else "game", event_date=day))
    session.flush()


def close_day(session, day, reason):
    if session.scalar(select(ClosedDay.id).where(ClosedDay.day == day)):
        raise Problem("That day is already marked closed.")
    if session.scalar(select(DailySale.id).where(DailySale.sold_on == day, DailySale.quantity > 0).limit(1)):
        raise Problem("Pies were sold that day, so it can't be a closed day.")
    session.add(ClosedDay(day=day, reason=reason or "Closed"))
    session.flush()


# ---------- Which holidays the shop closes for ----------

def ask_about_holidays(session, today):
    """True during setup, and again when the last answer is about to run out."""
    settings = session.scalar(select(RestaurantSettings))
    if settings is None:
        return False
    through = settings.closed_holidays_through
    return through is None or through < today + ASK_AGAIN


def holiday_choices(today):
    """{date: names} for the next 12 months."""
    return {day: ", ".join(names) for year in (today.year, today.year + 1)
            for day, names in sorted(ny_holidays(year).items()) if today <= day < today + HOLIDAYS_FOR}


def close_holidays(session, days, today):
    """Save the holidays picked as closed days. None picked is an answer too."""
    choices = holiday_choices(today)
    closed = closed_between(session, today, today + HOLIDAYS_FOR)
    for day in sorted(set(days)):
        if day not in choices:
            raise Problem("Choose holidays from the list.")
        if day not in closed:
            close_day(session, day, choices[day])
    session.scalar(select(RestaurantSettings)).closed_holidays_through = today + HOLIDAYS_FOR
    session.flush()
