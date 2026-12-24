"""The shop's own date and time, and the error for input a person can fix."""
from datetime import timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select

from fme.costing import round_half_up
from fme.db import admin_session
from fme.models import Restaurant, RestaurantSettings, utcnow


class Problem(ValueError):
    """Something the user can fix. The message is shown to them."""


def _zone(session):
    if "zone" not in session.info:  # looked up once per session: a schedule converts many times
        session.info["zone"] = ZoneInfo(session.scalar(select(RestaurantSettings.time_zone)) or "UTC")
    return session.info["zone"]


def to_local(session, moment):
    """A stored UTC time as the shop's clock shows it."""
    return moment.replace(tzinfo=timezone.utc).astimezone(_zone(session)).replace(tzinfo=None)


def to_utc(session, moment):
    """A time on the shop's clock, as UTC for storing."""
    return moment.replace(tzinfo=_zone(session)).astimezone(timezone.utc).replace(tzinfo=None)


def now_utc(session):
    """The shop's clock in UTC, for comparing with stored times. The demo shop's clock stands still."""
    if "demo_now" not in session.info:
        session.info["demo_now"] = session.scalar(select(RestaurantSettings.demo_now))
    return session.info["demo_now"] or utcnow()


def demo_day(session):
    """The fixed date of the demo shop, or None for a real one."""
    now = now_utc(session)
    return to_local(session, now).date() if session.info["demo_now"] else None


def shop_now(session):
    return to_local(session, now_utc(session))


def shop_today(session):
    return shop_now(session).date()


def show_clock(moment):
    """10 AM, or 10:30 AM"""
    minutes = f":{moment:%M}" if moment.minute else ""
    return f"{moment.hour % 12 or 12}{minutes} {'AM' if moment.hour < 12 else 'PM'}"


def show_hours(minutes):
    """450 -> 7.5"""
    return f"{minutes / 60:.2f}".rstrip("0").rstrip(".")


def show_quantity(value, places=1):
    """12.0 -> 12, 12.25 -> 12.3 (half-up)"""
    shown = f"{round_half_up(Decimal(value), places):,f}"
    return shown.rstrip("0").rstrip(".") if "." in shown else shown


def show_day(value):
    return f"{value:%a, %b} {value.day}"


def show_size(size):
    """xl -> XL, large -> large"""
    return size.upper() if size.startswith("x") else size


def find_shop(engine, slug):
    """A shop's id and name from its public address, or None. Reads nothing else."""
    with admin_session(engine) as session:
        return session.execute(select(Restaurant.id, Restaurant.name).where(Restaurant.slug == slug)).one_or_none()
