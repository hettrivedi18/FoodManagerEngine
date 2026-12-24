"""Hours, estimated pay and sick leave. Hours come from published shifts: there is no time clock."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select

from fme.costing import round_half_up
from fme.models import Request, Schedule, Shift, StaffProfile, User
from fme.ny_rules import (
    Rules, block, by_day, call_in_minutes_owed, overtime_minutes, sick_minutes_earned, spread_hours_owed, worked,
)
from fme.shop import to_local


@dataclass(frozen=True)
class Pay:
    """Dollars before tax. Only the total is rounded."""
    minutes: int
    overtime_minutes: int
    regular: Decimal
    overtime: Decimal
    spread: Decimal
    call_in: Decimal
    sick: Decimal

    @property
    def total(self):
        return round_half_up(self.regular + self.overtime + self.spread + self.call_in + self.sick, 2)


def week_pay(rules, wage_cents, blocks, week_start, sick_minutes=0):
    """Estimated pay for one person's Monday to Sunday."""
    rate = Decimal(wage_cents) / 100
    extra = overtime_minutes(rules, blocks, week_start)
    spread = call_in = Decimal(0)
    for day, items in by_day(blocks).items():
        minimum = rules.minimum_wage(day)
        spread += minimum * spread_hours_owed(rules, items, day)
        if any(item.sent_home for item in items):
            call_in += minimum * call_in_minutes_owed(rules, items, day) / 60
    return Pay(
        minutes=worked(blocks), overtime_minutes=extra,
        regular=rate * (worked(blocks) - extra) / 60,
        overtime=rate * Decimal(rules.get("overtime", week_start)["rate"]) * extra / 60,
        spread=spread, call_in=call_in, sick=rate * sick_minutes / 60)


def ended_shifts(session, now, *conditions):
    """Published shifts that somebody worked. `now` is UTC."""
    return session.scalars(
        select(Shift).join(Schedule, Schedule.id == Shift.schedule_id)
        .where(Schedule.status == "published", Shift.staff_profile_id.is_not(None),
               func.coalesce(Shift.sent_home_at, Shift.ends_at) <= now, *conditions)
        .order_by(Shift.starts_at)).all()


def team_size(session):
    return session.scalar(select(func.count()).select_from(StaffProfile)
                          .join(User, User.id == StaffProfile.user_id).where(User.active))


def sick_is_paid(session, rules, day):
    """Shops with 4 or fewer people may give unpaid sick leave."""
    return team_size(session) >= rules.get("sick_leave", day)["paid_from"]


def sick_calls(session, *conditions):
    return session.scalars(select(Request).where(
        Request.kind == "sick", Request.sick_minutes.is_not(None), *conditions)).all()


def sick_balance(session, profile, now):
    """Minutes of sick leave this person can use now. Unused time carries over, but one year's use is capped."""
    rules, people = Rules(session), team_size(session)
    this_year = to_local(session, now).year
    minutes, used = defaultdict(int), defaultdict(int)
    for shift in ended_shifts(session, now, Shift.staff_profile_id == profile.id):
        item = block(session, shift)
        minutes[item.day.year] += item.minutes
    for call in sick_calls(session, Request.staff_profile_id == profile.id):
        used[call.starts_on.year] += call.sick_minutes
    left, last = 0, max([this_year, *used])  # a sick call can be for a shift early next year
    for year in range(min([this_year, *minutes, *used]), last + 1):
        day = to_local(session, now).date().replace(year=year, month=12, day=31)
        left = max(0, left + sick_minutes_earned(rules, minutes[year], people, day) - used[year])
    cap = sick_minutes_earned(rules, 10**9, people, day)
    return max(0, min(left, cap - used[last]))


def labor_cost(session, first, last, now):
    """Estimated pay of hourly staff for the days from `first` to `last`, or None with no published shifts.

    Overtime depends on the whole week, so this is each week's pay up to `last` minus its pay before `first`.
    """
    rules = Rules(session)
    wages = dict(session.execute(select(StaffProfile.id, StaffProfile.hourly_wage_cents)).all())
    monday = first - timedelta(days=first.weekday())
    weeks, found = defaultdict(list), False
    for shift in ended_shifts(session, now, Schedule.week_start.between(monday, last)):
        item = block(session, shift)
        if item.day <= last:
            weeks[shift.staff_profile_id, item.day - timedelta(days=item.day.weekday())].append(item)
            found = found or item.day >= first
    if not found:
        return None
    total = Decimal(0)
    for (person, week), items in weeks.items():
        if wages[person] is not None:
            total += week_pay(rules, wages[person], items, week).total
            total -= week_pay(rules, wages[person], [item for item in items if item.day < first], week).total
    if sick_is_paid(session, rules, last):
        for call in sick_calls(session, Request.starts_on.between(first, last)):
            total += Decimal(wages[call.staff_profile_id] or 0) * call.sick_minutes / 6000
    return round_half_up(total, 2)
