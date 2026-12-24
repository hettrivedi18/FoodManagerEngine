"""Staff requests: sick calls, time off, swaps, open shifts and pay advances. `now` is UTC."""
from datetime import timedelta

from sqlalchemy import func, or_, select

from fme.models import Request, Schedule, Shift, StaffProfile, User
from fme.notifications import notify
from fme.ny_rules import Rules, block
from fme.pay import sick_balance
from fme.schedule import assign, check_cover, close_asks, cover, describe
from fme.shop import Problem

LABELS = {"sick": "Sick call", "time_off": "Time off", "swap": "Swap", "pay_advance": "Pay advance",
          "pickup": "Open shift"}
MAX_ADVANCE_CENTS = 200_000
FURTHEST_OFF = timedelta(days=366)


def _add(session, profile, kind, details, **values):
    request = Request(staff_profile_id=profile.id, kind=kind, status="pending", details=details or None, **values)
    session.add(request)
    session.flush()
    return request


def _check_shift(profile, shift, now):
    if shift is None or shift.staff_profile_id != profile.id or shift.schedule.status != "published":
        raise Problem("Choose one of your shifts.")
    if shift.starts_at <= now:
        raise Problem("That shift already started. Talk to your manager.")


def call_in_sick(session, profile, shift, details, now):
    """Takes effect at once: the shift needs cover. Uses the sick leave they have."""
    _check_shift(profile, shift, now)
    item = block(session, shift)
    close_asks(session, shift)
    request = _add(session, profile, "sick", details, shift_id=shift.id, starts_on=item.day, ends_on=item.day,
                   sick_minutes=min(item.minutes, sick_balance(session, profile, now)))
    shift.staff_profile_id, shift.called_out_id = None, profile.id
    session.flush()
    return request


def ask_time_off(session, profile, first, last, details, today):
    if first < today or last < first:
        raise Problem("Choose a first day from today on, and a last day that isn't before it.")
    if last > today + FURTHEST_OFF:
        raise Problem("Choose days within the next year.")
    return _add(session, profile, "time_off", details, starts_on=first, ends_on=last)


def ask_swap(session, profile, shift, coworker, details, now):
    """Offer a shift to a coworker. They agree first, then the manager decides."""
    _check_shift(profile, shift, now)
    if coworker.id == profile.id or not coworker.user.active or coworker.user.role != "staff":
        raise Problem("Choose a coworker.")
    if session.scalar(select(Request.id).where(
            Request.shift_id == shift.id, Request.kind == "swap", Request.status == "pending")):
        raise Problem("You already asked to swap this shift.")
    request = _add(session, profile, "swap", details, shift_id=shift.id, coworker_id=coworker.id)
    notify(session, coworker.user_id, f"{profile.user.name} asks you to take {describe(session, shift)}. "
                                      "Answer under Requests.")
    return request


def _asked_for(session, profile):
    """Ids of open shifts this person is waiting to hear about."""
    return set(session.scalars(select(Request.shift_id).where(
        Request.staff_profile_id == profile.id, Request.kind == "pickup", Request.status == "pending")))


def open_shifts(session, profile, now):
    """[(shift, their week in minutes with it, already asked)] for published shifts this person could take."""
    rules, asked, found = Rules(session), _asked_for(session, profile), []
    for shift in session.scalars(
            select(Shift).join(Schedule, Schedule.id == Shift.schedule_id)
            .where(Schedule.status == "published", Shift.staff_profile_id.is_(None), Shift.starts_at > now,
                   Shift.job.in_(profile.jobs)).order_by(Shift.starts_at, Shift.id)):
        try:
            found.append((shift, check_cover(session, shift, profile, rules).minutes, shift.id in asked))
        except Problem:
            continue
    return found


def _check_open(shift, now):
    if shift is None or shift.staff_profile_id is not None or shift.schedule.status != "published" \
            or shift.starts_at <= now:
        raise Problem("This shift isn't open anymore.")


def ask_pickup(session, profile, shift, now):
    """Ask for an open shift. The manager decides."""
    _check_open(shift, now)
    if shift.job not in profile.jobs:
        raise Problem("This shift is for a job you don't work. Talk to your manager.")
    if shift.id in _asked_for(session, profile):
        raise Problem("You already asked for this shift.")
    check_cover(session, shift, profile)
    return _add(session, profile, "pickup", None, shift_id=shift.id)


def ask_pay_advance(session, profile, amount_cents, details):
    if not 0 < amount_cents <= MAX_ADVANCE_CENTS:
        raise Problem(f"Ask for an amount from $0.01 to ${MAX_ADVANCE_CENTS // 100:,}.")
    if session.scalar(select(Request.id).where(
            Request.staff_profile_id == profile.id, Request.kind == "pay_advance", Request.status == "pending")):
        raise Problem("You already have a pay advance waiting for an answer.")
    return _add(session, profile, "pay_advance", details, amount_cents=amount_cents)


def _need_pending(request):
    if request.status != "pending":
        raise Problem("This request was already answered.")


def answer_swap(session, profile, request, agree, now):
    """The coworker's yes or no."""
    _need_pending(request)
    if request.coworker_id != profile.id or request.agreed_at is not None:
        raise Problem("This request was already answered.")
    if agree:
        request.agreed_at = now
    else:
        request.status, request.decided_at = "denied", now
        notify(session, session.get(StaffProfile, request.staff_profile_id).user_id,
               f"{profile.user.name} can't take {describe(session, request.shift)}.")


def cancel(session, profile, request):
    _need_pending(request)
    if request.staff_profile_id != profile.id or request.kind == "sick":
        raise Problem("A sick call can't be cancelled here. Talk to your manager.")
    session.delete(request)
    session.flush()


def decide(session, request, approve, user_id, now):
    """The manager's answer. A sick call can only be marked seen (approved)."""
    _need_pending(request)
    person = session.get(StaffProfile, request.staff_profile_id)
    if request.kind == "sick" and not approve:
        raise Problem("A sick call can't be denied. Find cover, or mark it seen.")
    if request.kind == "swap" and approve:
        shift, coworker = request.shift, session.get(StaffProfile, request.coworker_id)
        if request.agreed_at is None:
            raise Problem(f"{coworker.user.name} hasn't agreed yet.")
        if shift.staff_profile_id != person.id or shift.starts_at <= now:
            raise Problem("This shift changed or already started, so it can't be swapped.")
        assign(session, shift, coworker)
        notify(session, coworker.user_id, f"New shift: {describe(session, shift)}.")
    if request.kind == "pickup" and approve:
        _check_open(request.shift, now)
        check_cover(session, request.shift, person)  # their week may have changed since they asked
    request.status = "approved" if approve else "denied"
    request.decided_by_id, request.decided_at = user_id, now
    if request.kind == "pickup" and approve:
        cover(session, request.shift, person, user_id, now)  # tells them, and closes other people's requests
    elif request.kind != "sick":
        notify(session, person.user_id, f"{summary(session, request)}: {request.status}.")
    session.flush()


def show_dates(first, last):
    text = f"{first:%b} {first.day}"
    return text if first == last else f"{text} – {last:%b} {last.day}"


def summary(session, request):
    """Time off, Dec 28 – Dec 30"""
    label = LABELS[request.kind]
    if request.kind == "pay_advance":
        return f"{label}, ${request.amount_cents / 100:,.2f}"
    if request.shift:
        return f"{label}, {describe(session, request.shift)}"
    return f"{label}, {show_dates(request.starts_on, request.ends_on)}" if request.starts_on else label


def _waiting_for_manager():
    """Pending, apart from swaps the coworker hasn't answered."""
    return Request.status == "pending", or_(Request.kind != "swap", Request.agreed_at.is_not(None))


def waiting_count(session):
    return session.scalar(select(func.count()).select_from(Request).where(*_waiting_for_manager()))


def asked_of(session, profile):
    """Swaps waiting for this person's yes or no."""
    return session.scalars(select(Request).where(
        Request.coworker_id == profile.id, Request.status == "pending", Request.agreed_at.is_(None))).all()


def for_manager(session):
    """[(request, who asked)]: waiting for the manager, then swaps waiting for a coworker, then the last 20 answered."""
    rows = select(Request, User.name).join(StaffProfile, StaffProfile.id == Request.staff_profile_id).join(
        User, User.id == StaffProfile.user_id)
    return (
        session.execute(rows.where(*_waiting_for_manager()).order_by(Request.id)).all(),
        session.execute(rows.where(Request.status == "pending", Request.kind == "swap",
                                   Request.agreed_at.is_(None)).order_by(Request.id)).all(),
        session.execute(rows.where(Request.status != "pending").order_by(Request.id.desc()).limit(20)).all(),
    )
