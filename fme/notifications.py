"""Messages for staff and managers, shown in the app only."""
from sqlalchemy import func, select, update

from fme.models import Notification, utcnow
from fme.shop import now_utc


def notify(session, user_id, message):
    session.add(Notification(user_id=user_id, message=message, created_at=now_utc(session)))


def unread(session, user_id):
    return session.scalar(select(func.count()).select_from(Notification).where(
        Notification.user_id == user_id, Notification.read_at.is_(None)))


def mark_all_read(session, user_id):
    session.execute(update(Notification).where(
        Notification.user_id == user_id, Notification.read_at.is_(None)).values(read_at=utcnow()))
