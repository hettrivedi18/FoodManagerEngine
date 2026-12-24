"""New York labor rules: the numbers, and warnings for one person's week.

Guidance, not legal advice. The app warns and the manager decides. Sources are listed in V2_PLAN.md.
"""
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import select

from fme.models import RestaurantSettings, Setting
from fme.shop import show_clock, show_hours, to_local

NOTE = "Guidance, not legal advice. Check NY DOL for current rules."

# Rows for the `settings` table: key -> (start date, value). To change a rule, add a row with a later
# date in a migration. Rules older than 2026 start on 2021-01-01, when NY sick leave began to be used.
RULES = {
    "ny_minimum_wage": (date(2026, 1, 1), {"upstate": "16.00", "downstate": "17.00"}),
    "ny_overtime": (date(2021, 1, 1), {"after_hours": 40, "rate": "1.5"}),
    "ny_spread": (date(2021, 1, 1), {"over_hours": 10, "extra_hours": 1}),
    "ny_call_in": (date(2021, 1, 1), {"hours": [3, 6, 8]}),  # for one, two and three shifts in a day
    "ny_meals": (date(2021, 1, 1), {"over_hours": 6, "noon": 30, "late": 45, "evening": 20}),
    "ny_sick_leave": (date(2021, 1, 1), {"per_hours": 30, "cap": 40, "large_cap": 56, "large_from": 100,
                                         "paid_from": 5}),
    "ny_minors": (date(2021, 1, 1), {
        "days": 6, "earliest": 6, "school_night": 22,
        "school": {"weekday": 4, "weekend": 8, "week": 28}, "no_school": {"weekday": 8, "weekend": 8, "week": 48}}),
}


def install(admin):
    """Add any missing rules. Needs admin_session: `settings` is shared by every shop."""
    saved = {tuple(row) for row in admin.execute(select(Setting.key, Setting.effective_on))}
    admin.add_all(Setting(key=key, effective_on=start, value=json.dumps(value))
                  for key, (start, value) in RULES.items() if (key, start) not in saved)


class Rules:
    """The rules as saved in `settings`, for this shop's wage region."""

    def __init__(self, session):
        self.region = session.scalar(select(RestaurantSettings.wage_region)) or "upstate"
        self._saved = defaultdict(list)
        for row in session.scalars(select(Setting).order_by(Setting.effective_on)):
            self._saved[row.key].append((row.effective_on, json.loads(row.value)))

    def get(self, name, day):
        """The rule in force on `day`, or the oldest one we have."""
        rows = self._saved[f"ny_{name}"]
        if not rows:
            raise LookupError(f"No ny_{name} rule in settings. Run: alembic upgrade head")
        return next((value for start, value in reversed(rows) if start <= day), rows[0][1])

    def minimum_wage(self, day):
        return Decimal(self.get("minimum_wage", day)[self.region])


@dataclass(frozen=True)
class Block:
    """One shift as worked or planned. `start` and `end` are on the shop's clock."""
    start: datetime
    end: datetime
    length: int         # minutes that really pass, so clock changes count correctly
    break_minutes: int = 0
    sent_home: bool = False

    @property
    def day(self):
        return self.start.date()

    @property
    def minutes(self):
        """Paid minutes. Meal breaks are unpaid."""
        return max(0, self.length - self.break_minutes)


def block(session, shift):
    end = shift.sent_home_at or shift.ends_at
    return Block(to_local(session, shift.starts_at), to_local(session, end),
                 int((end - shift.starts_at).total_seconds()) // 60, shift.break_minutes,
                 shift.sent_home_at is not None)


@dataclass(frozen=True)
class RuleWarning:
    rule: str
    text: str


def by_day(blocks):
    days = defaultdict(list)
    for item in sorted(blocks, key=lambda item: item.start):
        days[item.day].append(item)
    return days


def worked(blocks):
    return sum(item.minutes for item in blocks)


# ---------- One function per rule ----------

def below_minimum(rules, wage_cents, day):
    return Decimal(wage_cents) / 100 < rules.minimum_wage(day)


def overtime_minutes(rules, blocks, day):
    return max(0, worked(blocks) - rules.get("overtime", day)["after_hours"] * 60)


def spread_hours_owed(rules, blocks, day):
    """Extra hours at minimum wage for one day's blocks, counting the time between shifts."""
    rule = rules.get("spread", day)
    blocks = sorted(blocks, key=lambda item: item.start)
    gaps = sum((after.start - before.end for before, after in zip(blocks, blocks[1:])), timedelta())
    minutes = sum(item.length for item in blocks) + gaps.total_seconds() / 60
    return rule["extra_hours"] if minutes > rule["over_hours"] * 60 else 0


def call_in_minutes_owed(rules, blocks, day):
    """Minutes at minimum wage that bring one day's blocks up to the guarantee."""
    hours = rules.get("call_in", day)["hours"]
    return max(0, hours[min(len(blocks), len(hours)) - 1] * 60 - worked(blocks))


def meal_minutes_needed(rules, item):
    rule = rules.get("meals", item.day)
    needed = 0
    if item.length > rule["over_hours"] * 60:
        late = not time(6) <= item.start.time() < time(13)
        needed = rule["late"] if late else rule["noon"]
    if item.start.hour < 11 and item.end > datetime.combine(item.day, time(19)):
        needed += rule["evening"]
    return needed


def sick_minutes_earned(rules, minutes_worked, people, day):
    """Sick leave for one calendar year. `people` is how many the shop employs."""
    rule = rules.get("sick_leave", day)
    cap = rule["large_cap"] if people >= rule["large_from"] else rule["cap"]
    return min(minutes_worked // rule["per_hours"], cap * 60)


def minor_warnings(rules, blocks, school_out=False, school_out_next_week=False):
    """For 16 and 17 year olds. The next week matters on Sunday night."""
    found = []
    if not blocks:
        return found
    days = by_day(blocks)
    rule = rules.get("minors", min(days))
    limits = rule["no_school" if school_out else "school"]
    for day, items in days.items():
        limit = limits["weekday" if day.weekday() < 4 else "weekend"]
        if worked(items) > limit * 60:
            found.append(f"{day:%a}: {show_hours(worked(items))} hours, minors can work {limit}")
        no_school_tomorrow = school_out_next_week if day.weekday() == 6 else school_out
        latest = datetime.combine(day, time()) + timedelta(days=1)
        if day.weekday() not in (4, 5) and not no_school_tomorrow:
            latest = datetime.combine(day, time(rule["school_night"]))
        if max(item.end for item in items) > latest:
            found.append(f"{day:%a}: ends after {'10 PM on a school night' if latest.hour else 'midnight'}")
        if items[0].start.hour < rule["earliest"]:
            found.append(f"{day:%a}: starts before {rule['earliest']} AM")
    if worked(blocks) > limits["week"] * 60:
        found.append(f"{show_hours(worked(blocks))} hours this week, minors can work {limits['week']}")
    if len(days) > rule["days"]:
        found.append(f"{len(days)} days this week, minors can work {rule['days']}")
    return [RuleWarning("Minor", text) for text in found]


def warnings(rules, blocks, wage_cents, minor=False, school_out=False, school_out_next_week=False):
    """Every warning for one person's week. No wage means salaried, so only meal breaks are checked."""
    found = []
    if not blocks:
        return found
    first = min(item.day for item in blocks)
    if wage_cents is not None:
        if below_minimum(rules, wage_cents, first):
            found.append(RuleWarning("Minimum wage", f"${wage_cents / 100:.2f} an hour is under the "
                                                 f"${rules.minimum_wage(first)} {rules.region} minimum"))
        overtime = overtime_minutes(rules, blocks, first)
        if overtime:
            found.append(RuleWarning("Overtime", f"{show_hours(worked(blocks))} hours, "
                                             f"{show_hours(overtime)} at 1.5 times pay"))
        for day, items in by_day(blocks).items():
            if spread_hours_owed(rules, items, day):
                found.append(RuleWarning("Spread of hours", f"{day:%a}: over 10 hours from start to end, "
                                                        "so 1 extra hour at minimum wage"))
            owed = call_in_minutes_owed(rules, items, day)
            if owed and any(item.sent_home for item in items):
                found.append(RuleWarning("Call-in pay", f"{day:%a}: sent home early, so {show_hours(owed)} more hours "
                                                    "at minimum wage"))
            elif owed:
                found.append(RuleWarning("Call-in pay", f"{day:%a}: {show_hours(worked(items))} hours is short. You may owe "
                                                    f"{show_hours(worked(items) + owed)}, unless it's a regular "
                                                    "weekly shift"))
    for item in sorted(blocks, key=lambda item: item.start):
        needed = meal_minutes_needed(rules, item)
        if item.break_minutes < needed and not item.sent_home:
            found.append(RuleWarning("Meal break", f"{item.day:%a}: {show_clock(item.start)} – {show_clock(item.end)} needs "
                                               f"{needed} minutes, {item.break_minutes} planned"))
    if minor:
        found += minor_warnings(rules, blocks, school_out, school_out_next_week)
    return found
