"""Customer complaints, grouped so repeats stand out."""
from collections import defaultdict
from datetime import datetime, time, timedelta

from sqlalchemy import select

from fme.models import CHANNELS, COMPLAINT_KINDS, Complaint
from fme.shop import Problem, shop_now, to_local, to_utc

KIND_LABELS = {"late": "Late", "cold": "Cold pizza", "wrong_order": "Wrong order",
               "quality": "Food quality", "staff": "Staff"}
CHANNEL_LABELS = {"phone": "Phone", "in_person": "In person", "delivery_app": "Delivery app", "review": "Review"}
DAYS = 7
EVENING = 17  # "all after 8 PM" is only worth saying about the evening


def log_complaint(session, user_id, kind, channel, happened_at, note=None):
    """`happened_at` is on the shop's clock."""
    if kind not in COMPLAINT_KINDS:
        raise Problem("Choose what the complaint is about.")
    if channel not in CHANNELS:
        raise Problem("Choose how you heard about it.")
    if happened_at > shop_now(session) + timedelta(minutes=5):  # allow for a phone's clock
        raise Problem("The time can't be in the future.")
    if note and len(note) > 1000:
        raise Problem("Keep the note under 1,000 characters.")
    session.add(Complaint(user_id=user_id, kind=kind, channel=channel, note=note or None,
                          happened_at=to_utc(session, happened_at)))
    session.flush()


def repeats(session, today):
    """This week's complaint types with 2 or more, most common first: [(count, label, pattern)]."""
    groups = defaultdict(list)
    first = to_utc(session, _midnight(today - timedelta(days=DAYS - 1)))
    last = to_utc(session, _midnight(today + timedelta(days=1)))
    for complaint in session.scalars(
            select(Complaint).where(Complaint.happened_at >= first, Complaint.happened_at < last)):
        groups[complaint.kind].append(complaint)
    found = []
    for kind, group in groups.items():
        if len(group) < 2:
            continue
        shared = []
        if len({complaint.channel for complaint in group}) == 1:
            shared.append(CHANNEL_LABELS[group[0].channel].lower())
        earliest = min(to_local(session, complaint.happened_at).hour for complaint in group)
        if earliest >= EVENING:
            shared.append(f"after {earliest - 12} PM")
        found.append((len(group), KIND_LABELS[kind], f"all {' '.join(shared)}" if shared else ""))
    return sorted(found, key=lambda group: (-group[0], group[1]))


def _midnight(day):
    return datetime.combine(day, time())
