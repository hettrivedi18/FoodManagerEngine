"""The shop's own date and time, and the error for input a person can fix."""
from datetime import timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select

from fme.models import RestaurantSettings, utcnow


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


def now_utc():
    """For comparing with stored times. Tests can fix it, like shop_now()."""
    return utcnow()


def shop_now(session):
    return to_local(session, utcnow())


def shop_today(session):
    return shop_now(session).date()


def show_clock(moment):
    """10 AM, or 10:30 AM"""
    minutes = f":{moment:%M}" if moment.minute else ""
    return f"{moment.hour % 12 or 12}{minutes} {'AM' if moment.hour < 12 else 'PM'}"


def show_hours(minutes):
    """450 -> 7.5"""
    return f"{minutes / 60:.2f}".rstrip("0").rstrip(".")
