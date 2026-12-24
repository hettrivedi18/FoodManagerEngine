"""The weekly schedule: shifts, publishing, warnings, and who can cover. Weeks start on Monday.

Shifts are stored in UTC. The functions here take and return times on the shop's clock, and `now` in UTC.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import func, select

from fme.models import JOBS, Availability, Request, Schedule, Shift, StaffProfile, User
from fme.ny_rules import Rules, RuleWarning, block, minor_warnings, warnings, worked
from fme.notifications import notify
from fme.security import record_audit
from fme.shop import Problem, show_clock, show_hours, to_local, to_utc

JOB_LABELS = {"dough_maker": "Dough", "pizza_maker": "Pizza maker", "oven": "Oven", "cashier": "Cashier",
              "driver": "Delivery", "dishwasher": "Dishwasher"}
MAX_SHIFT_HOURS = 16


def monday_of(day):
    return day - timedelta(days=day.weekday())


def find_week(session, week_start):
    return session.scalar(select(Schedule).where(Schedule.week_start == week_start))


def ensure_week(session, week_start):
    week = find_week(session, week_start)
    if week is None:
        week = Schedule(week_start=week_start, status="draft", school_out=False)
        session.add(week)
        session.flush()
    return week


def school_out(session, week_start):
    week = find_week(session, week_start)
    return week is not None and week.school_out


def week_shifts(session, week_start, *conditions):
    return session.scalars(
        select(Shift).join(Schedule, Schedule.id == Shift.schedule_id)
        .where(Schedule.week_start == week_start, *conditions).order_by(Shift.starts_at, Shift.id)).all()


def describe(session, shift):
    """Fri, Dec 25, 2 PM – 10 PM (Oven)"""
    start, end = to_local(session, shift.starts_at), to_local(session, shift.ends_at)
    return f"{start:%a, %b} {start.day}, {show_clock(start)} – {show_clock(end)} ({JOB_LABELS[shift.job]})"


# ---------- Changing shifts ----------

def overlapping(session, profile_id, starts_at, ends_at, except_id=None):
    return session.scalar(select(Shift).where(
        Shift.staff_profile_id == profile_id, Shift.id != (except_id or 0),
        Shift.starts_at < ends_at, func.coalesce(Shift.sent_home_at, Shift.ends_at) > starts_at).limit(1))


def assign(session, shift, profile):
    """Give the shift to someone, or to nobody. Checks that they're active and free."""
    if profile is not None:
        if not profile.user.active:
            raise Problem(f"{profile.user.name} is deactivated.")
        clash = overlapping(session, profile.id, shift.starts_at, shift.ends_at, shift.id)
        if clash:
            raise Problem(f"{profile.user.name} already works {describe(session, clash)}.")
    shift.staff_profile_id = profile.id if profile else None


def _published(session, shift):
    return session.get(Schedule, shift.schedule_id).status == "published"


def _tell(session, shift, profile_id, message):
    """Notify someone about a shift, once staff can see it."""
    if profile_id and _published(session, shift):
        notify(session, session.get(StaffProfile, profile_id).user_id, message)


def close_asks(session, shift):
    """The shift changed or was filled, so swaps and pick-ups people asked for no longer match it."""
    for ask in session.scalars(select(Request).where(
            Request.shift_id == shift.id, Request.kind.in_(("swap", "pickup")), Request.status == "pending")):
        if ask.kind == "pickup" and ask.staff_profile_id == shift.staff_profile_id:
            ask.status = "approved"  # the manager gave them the shift another way
            continue
        ask.status = "denied"
        filled = ask.kind == "pickup" and shift.staff_profile_id is not None
        notify(session, session.get(StaffProfile, ask.staff_profile_id).user_id,
               f"Your {'swap' if ask.kind == 'swap' else 'request'} for {describe(session, shift)} was closed because "
               f"{'someone else has it now' if filled else 'the shift changed'}.")


def settle_sick_calls(session, shift, user_id, now):
    for call in session.scalars(select(Request).where(
            Request.shift_id == shift.id, Request.kind == "sick", Request.status == "pending")):
        call.status, call.decided_by_id, call.decided_at = "approved", user_id, now


def save_shift(session, shift, profile, job, day, starts, ends, break_minutes, user_id, now):
    """Create a shift (`shift` is None) or change one. An end at or before the start is the next day."""
    if job not in JOBS:
        raise Problem("Choose a job.")
    end_day = day if ends > starts else day + timedelta(days=1)
    starts_at = to_utc(session, datetime.combine(day, starts))
    ends_at = to_utc(session, datetime.combine(end_day, ends))
    length = int((ends_at - starts_at).total_seconds()) // 60
    if not 0 < length <= MAX_SHIFT_HOURS * 60:
        raise Problem(f"A shift can be at most {MAX_SHIFT_HOURS} hours. Check the start and end times.")
    if not 0 <= break_minutes < length:
        raise Problem("The break must be shorter than the shift.")

    before = (shift.staff_profile_id, describe(session, shift), _published(session, shift)) if shift else None
    values = (shift.schedule_id, shift.job, shift.starts_at, shift.ends_at, shift.staff_profile_id) if shift else None
    if shift is None:
        shift = Shift()
    shift.schedule_id = ensure_week(session, monday_of(day)).id
    if (shift.starts_at, shift.ends_at) != (starts_at, ends_at):
        shift.sent_home_at = None
    shift.job, shift.starts_at, shift.ends_at, shift.break_minutes = job, starts_at, ends_at, break_minutes
    with session.no_autoflush:
        assign(session, shift, profile)
    session.add(shift)
    session.flush()

    changed = values != (shift.schedule_id, job, starts_at, ends_at, shift.staff_profile_id)
    if before and changed:
        close_asks(session, shift)
    if profile:
        settle_sick_calls(session, shift, user_id, now)
    if changed:
        old_person, old_text, was_published = before or (None, "", False)
        if old_person and old_person != shift.staff_profile_id and was_published:
            notify(session, session.get(StaffProfile, old_person).user_id, f"You're no longer working {old_text}.")
        elif old_person and old_person == shift.staff_profile_id:
            if _published(session, shift):
                notify(session, profile.user_id, f"Your shift changed: {old_text} is now {describe(session, shift)}.")
            elif was_published:
                notify(session, profile.user_id, f"You're no longer working {old_text}.")
        if old_person != shift.staff_profile_id:
            _tell(session, shift, shift.staff_profile_id, f"New shift: {describe(session, shift)}.")
    return shift


def cover(session, shift, profile, user_id, now):
    """Give an open shift to someone."""
    if shift.staff_profile_id is not None:
        raise Problem("Someone already has this shift.")
    assign(session, shift, profile)
    settle_sick_calls(session, shift, user_id, now)
    close_asks(session, shift)
    _tell(session, shift, profile.id, f"New shift: {describe(session, shift)}.")
    session.flush()


def delete_shift(session, shift):
    close_asks(session, shift)
    _tell(session, shift, shift.staff_profile_id, f"You're no longer working {describe(session, shift)}.")
    for request in session.scalars(select(Request).where(Request.shift_id == shift.id)):
        request.shift_id = None
        if request.kind == "sick" and request.status == "pending":
            request.status = "approved"
    session.flush()
    session.delete(shift)
    session.flush()


def send_home(session, shift, at, break_minutes, now):
    """Record that someone was sent home early. `at` is a time on the shop's clock."""
    start = to_local(session, shift.starts_at)
    day = start.date() if at > start.time() else start.date() + timedelta(days=1)
    left_at = to_utc(session, datetime.combine(day, at))
    if shift.staff_profile_id is None or not _published(session, shift):
        raise Problem("Only a published shift that someone is working can end early.")
    if not shift.starts_at < left_at < shift.ends_at or left_at > now:
        raise Problem("Enter a time after the shift started, before it was due to end, and not in the future.")
    if not 0 <= break_minutes < (left_at - shift.starts_at).total_seconds() / 60:
        raise Problem("The break must be shorter than the time worked.")
    shift.sent_home_at, shift.break_minutes = left_at, break_minutes


# ---------- The week as the manager sees it ----------

@dataclass
class Row:
    profile: StaffProfile
    minutes: int                                   # the whole week, whatever the filter shows
    warnings: list
    days: dict = field(default_factory=dict)       # date -> shifts


@dataclass
class Week:
    start: object
    saved: Schedule | None
    rows: list
    open: dict                                     # date -> shifts without a person

    @property
    def days(self):
        return [self.start + timedelta(days=n) for n in range(7)]

    @property
    def published(self):
        return self.saved is not None and self.saved.status == "published"

    @property
    def warning_count(self):
        return sum(len(row.warnings) for row in self.rows)


def people(session):
    """[(profile, user)] for everyone who can be scheduled, by name."""
    return session.execute(select(StaffProfile, User).join(User, User.id == StaffProfile.user_id)
                           .where(User.active).order_by(User.name)).all()


def _days(session, shifts):
    days = defaultdict(list)
    for shift in shifts:
        days[to_local(session, shift.starts_at).date()].append(shift)
    return days


def week_view(session, week_start, job=None):
    rules, saved, mine = Rules(session), find_week(session, week_start), defaultdict(list)
    out, out_next = school_out(session, week_start), school_out(session, week_start + timedelta(days=7))
    for shift in week_shifts(session, week_start):
        mine[shift.staff_profile_id].append(shift)

    def shown(shifts):
        return _days(session, [shift for shift in shifts if job in (None, shift.job)])

    rows = []
    for profile, user in session.execute(
            select(StaffProfile, User).join(User, User.id == StaffProfile.user_id).order_by(User.name)):
        shifts = mine[profile.id]
        if not shifts and not user.active:
            continue
        if job and profile.job != job and all(shift.job != job for shift in shifts):
            continue
        blocks = [block(session, shift) for shift in shifts]
        rows.append(Row(profile, worked(blocks),
                        warnings(rules, blocks, profile.hourly_wage_cents, profile.minor, out, out_next)
                        + time_off_conflicts(session, profile, blocks), shown(shifts)))
    return Week(week_start, saved, rows, shown(mine[None]))


def publish(session, week_start, user_id, now):
    week = find_week(session, week_start)
    if week is None or not week_shifts(session, week_start):
        raise Problem("Add a shift before publishing.")
    if week.status == "published":
        raise Problem("This week is already published. Changes you make reach staff right away.")
    week.status, week.published_at = "published", now
    record_audit(session, user_id, "schedule_published", week_start=week_start.isoformat(),
                 warnings=week_view(session, week_start).warning_count)
    for profile_id in {shift.staff_profile_id for shift in week_shifts(session, week_start)} - {None}:
        notify(session, session.get(StaffProfile, profile_id).user_id,
               f"The schedule for the week of {week_start:%b} {week_start.day} is out.")


# ---------- Covers ----------

def time_off(session, profile_id, item):
    """True if approved time off touches this block."""
    last = (item.end - timedelta(minutes=1)).date()
    return session.scalar(select(Request.id).where(
        Request.staff_profile_id == profile_id, Request.kind == "time_off", Request.status == "approved",
        Request.starts_on <= last, Request.ends_on >= item.day).limit(1)) is not None


def time_off_conflicts(session, profile, blocks):
    return [RuleWarning("Time off", f"{item.day:%a}: they have approved time off")
            for item in blocks if time_off(session, profile.id, item)]


def available(rows, item):
    """Whether availability allows this block: True, False, or None if they haven't set any."""
    if not rows:
        return None
    row = next((row for row in rows if row.weekday == item.day.weekday()), None)
    if row is None or row.starts is None:
        return False
    opens = datetime.combine(item.day, row.starts)
    closes = datetime.combine(item.day, row.ends) + timedelta(days=0 if row.ends > row.starts else 1)
    return opens <= item.start and item.end <= closes


@dataclass
class Cover:
    profile: StaffProfile
    minutes: int            # their week, with this shift
    same_job: bool          # their main job, or one they also work
    asked: bool             # False: they haven't set their availability
    warnings: list          # new ones this shift would add


def check_cover(session, shift, profile, rules=None):
    """What taking this shift means for someone's week. Raises Problem if they can't take it."""
    rules, item, name = rules or Rules(session), block(session, shift), profile.user.name
    monday = monday_of(item.day)
    if not profile.user.active:
        raise Problem(f"{name} is deactivated.")
    if session.scalar(select(Request.id).where(Request.staff_profile_id == profile.id, Request.kind == "sick",
                                               Request.starts_on == item.day).limit(1)):
        raise Problem(f"{name} called in sick that day.")
    free = available(session.scalars(select(Availability).where(
        Availability.staff_profile_id == profile.id)).all(), item)
    if free is False:
        raise Problem(f"{name} isn't available then.")
    if time_off(session, profile.id, item):
        raise Problem(f"{name} has approved time off then.")
    clash = overlapping(session, profile.id, shift.starts_at, shift.ends_at, shift.id)
    if clash:
        raise Problem(f"{name} already works {describe(session, clash)}.")

    before = [block(session, other) for other in week_shifts(session, monday, Shift.staff_profile_id == profile.id)]
    after = [*before, item]
    limit = rules.get("overtime", item.day)["after_hours"]
    if worked(after) > limit * 60:
        raise Problem(f"{name} would work {show_hours(worked(after))} hours that week, over {limit}.")
    out, out_next = school_out(session, monday), school_out(session, monday + timedelta(days=7))
    if profile.minor:
        old = minor_warnings(rules, before, out, out_next)
        new = [each.text for each in minor_warnings(rules, after, out, out_next) if each not in old]
        if new:
            raise Problem(f"{name} is under 18. {'; '.join(new)}.")
    old = warnings(rules, before, profile.hourly_wage_cents, profile.minor, out, out_next)
    return Cover(profile, worked(after), shift.job in profile.jobs, free is not None, [
        new for new in warnings(rules, after, profile.hourly_wage_cents, profile.minor, out, out_next)
        if new not in old])


def covers(session, shift):
    """Who could take this shift without going into overtime. Same job first, then fewest hours."""
    rules, found = Rules(session), []
    for profile, _ in people(session):
        try:
            found.append(check_cover(session, shift, profile, rules))
        except Problem:
            continue
    return sorted(found, key=lambda cover: (not cover.same_job, cover.minutes))


def working_now(session, now):
    """[(user name, shift)] for published shifts in progress."""
    return session.execute(
        select(User.name, Shift).join(StaffProfile, StaffProfile.id == Shift.staff_profile_id)
        .join(User, User.id == StaffProfile.user_id).join(Schedule, Schedule.id == Shift.schedule_id)
        .where(Schedule.status == "published", Shift.starts_at <= now,
               func.coalesce(Shift.sent_home_at, Shift.ends_at) > now)
        .order_by(Shift.starts_at, User.name)).all()
