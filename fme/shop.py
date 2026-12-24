"""The shop's own date and time, and the error for input a person can fix."""
from datetime import timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select

from fme.models import RestaurantSettings, utcnow


class Problem(ValueError):
    """Something the user can fix. The message is shown to them."""


def _zone(session):
    return ZoneInfo(session.scalar(select(RestaurantSettings.time_zone)) or "UTC")


def to_local(session, moment):
    """A stored UTC time as the shop's clock shows it."""
    return moment.replace(tzinfo=timezone.utc).astimezone(_zone(session)).replace(tzinfo=None)


def to_utc(session, moment):
    """A time on the shop's clock, as UTC for storing."""
    return moment.replace(tzinfo=_zone(session)).astimezone(timezone.utc).replace(tzinfo=None)


def shop_now(session):
    return to_local(session, utcnow())


def shop_today(session):
    return shop_now(session).date()
