"""Staff profiles, availability, documents, and deactivating people."""
import secrets
from datetime import time

from sqlalchemy import delete, or_, select, update

from fme.models import JOBS, AccountToken, Availability, Document, Request, Shift, StaffProfile
from fme.notifications import notify
from fme.security import record_audit
from fme.shop import Problem, now_utc

MAX_FILE_MB = 5
FILE_TYPES = {b"%PDF-": "application/pdf", b"\x89PNG\r\n\x1a\n": "image/png", b"\xff\xd8\xff": "image/jpeg"}


def profile_of(session, user_id):
    return session.scalar(select(StaffProfile).where(StaffProfile.user_id == user_id))


def save_profile(session, user, by_id, job, also_jobs, wage_cents, minor, today):
    """Create or change someone's job and pay. Only managers can be salaried (no hourly wage)."""
    if job not in JOBS or not set(also_jobs) <= set(JOBS):
        raise Problem("Choose a job.")
    if wage_cents is None and user.role != "manager":
        raise Problem("Enter an hourly wage.")
    if wage_cents == 0:
        raise Problem("The wage can't be $0.")
    profile = profile_of(session, user.id)
    if profile is None:
        profile = StaffProfile(user_id=user.id, hired_on=today)
        session.add(profile)
    old = profile.hourly_wage_cents
    profile.job, profile.hourly_wage_cents, profile.minor = job, wage_cents, minor
    profile.also_jobs = [other for other in JOBS if other in also_jobs and other != job]
    if old != wage_cents:
        record_audit(session, by_id, "wage_changed", for_user_id=user.id, old_cents=old, new_cents=wage_cents)
    session.flush()
    return profile


def set_availability(session, profile, days):
    """`days` maps each weekday (0 = Monday) to (starts, ends), or None if they can't work."""
    session.execute(delete(Availability).where(Availability.staff_profile_id == profile.id))
    for weekday in range(7):
        starts, ends = days.get(weekday) or (None, None)
        if (starts is None) != (ends is None):
            raise Problem("Enter both a start and an end time.")
        session.add(Availability(staff_profile_id=profile.id, weekday=weekday, starts=starts, ends=ends))
    session.flush()


def availability(session, profile):
    return {row.weekday: row for row in session.scalars(
        select(Availability).where(Availability.staff_profile_id == profile.id))}


ALL_DAY = (time(0), time(0))


def deactivate(session, user, by_id):
    """End someone's access now. Their future shifts open up and their requests close; history stays."""
    if user.role == "manager":
        raise Problem("Managers can't be deactivated here.")
    if not user.active:
        raise Problem(f"{user.name} is already deactivated.")
    now, opened = now_utc(session), 0
    user.active = False
    user.session_key = secrets.token_urlsafe(32)  # ends their sessions
    session.execute(update(AccountToken).where(
        AccountToken.user_id == user.id, AccountToken.used_at.is_(None)).values(used_at=now))
    profile = profile_of(session, user.id)
    if profile:
        for shift in session.scalars(select(Shift).where(
                Shift.staff_profile_id == profile.id, Shift.starts_at > now)):
            shift.staff_profile_id = None
            opened += 1
        for request in session.scalars(select(Request).where(
                Request.status == "pending",
                or_(Request.staff_profile_id == profile.id, Request.coworker_id == profile.id))):
            # Their sick calls really happened, so those are marked seen, not denied.
            request.status = "approved" if request.kind == "sick" else "denied"
            request.decided_by_id, request.decided_at = by_id, now
            if request.staff_profile_id != profile.id:
                notify(session, session.get(StaffProfile, request.staff_profile_id).user_id,
                       f"Your swap was closed because {user.name} can't take the shift.")
    record_audit(session, by_id, "staff_deactivated", for_user_id=user.id, shifts_opened=opened)
    session.flush()
    return opened


def reactivate(session, user, by_id):
    if user.active:
        raise Problem(f"{user.name} is already active.")
    user.active = True
    record_audit(session, by_id, "staff_reactivated", for_user_id=user.id)


def add_document(session, profile, name, content):
    """Save a file. Its type comes from its first bytes, not from its name."""
    if not name:
        raise Problem("Enter a name for the document.")
    if not content:
        raise Problem("Choose a file.")
    if len(content) > MAX_FILE_MB * 1024 * 1024:
        raise Problem(f"The file must be {MAX_FILE_MB} MB or smaller.")
    kind = next((kind for start, kind in FILE_TYPES.items() if content.startswith(start)), None)
    if kind is None:
        raise Problem("Upload a PDF, PNG or JPEG file.")
    document = Document(staff_profile_id=profile.id, name=name, content_type=kind, content=content)
    session.add(document)
    notify(session, profile.user_id, f"New document: {name}.")
    session.flush()
    return document


def documents(session, profile):
    return session.scalars(select(Document).where(Document.staff_profile_id == profile.id)
                           .order_by(Document.id.desc())).all()
