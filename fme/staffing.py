"""How many people each job needs for the pies expected, compared with the schedule. Suggestions only."""
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import select

from fme.forecast import forecast, round_up
from fme.models import JOBS, Shift, StaffingRule
from fme.shop import Problem, to_utc

DAYS_AHEAD = 14


@dataclass
class Suggestion:
    job: str
    need: int
    planned: int

    @property
    def extra(self):
        return self.need - self.planned


def rules(session):
    return {rule.job: rule for rule in session.scalars(select(StaffingRule))}


def people_needed(rule, pies):
    by_pies = round_up(Decimal(pies) / rule.pies_per_person) if rule.pies_per_person else 0
    return max(rule.minimum, by_pies)


def planned(session, day):
    """{job: people}, counting open shifts and drafts. Two shifts by one person count once."""
    start, end = (to_utc(session, datetime.combine(when, time())) for when in (day, day + timedelta(days=1)))
    people = {}
    for shift in session.scalars(select(Shift).where(Shift.starts_at >= start, Shift.starts_at < end)):
        people.setdefault(shift.job, set()).add(shift.staff_profile_id or f"open {shift.id}")
    return {job: len(who) for job, who in people.items()}


def suggestions(session, days, today):
    """{day: (Forecast, [Suggestion])} for days that need more people than planned."""
    saved = rules(session)
    days = [day for day in days if today <= day <= today + timedelta(days=DAYS_AHEAD)]
    if not saved or not days:
        return {}
    found = {}
    for day, expected in forecast(session, days, today).items():
        if not expected.pies:  # closed, or nothing to go on
            continue
        have = planned(session, day)
        short = [Suggestion(job, people_needed(saved[job], expected.total), have.get(job, 0))
                 for job in JOBS if job in saved]
        short = [suggestion for suggestion in short if suggestion.extra > 0]
        if short:
            found[day] = expected, short
    return found


def set_rule(session, job, minimum, pies_per_person):
    """Save a job's numbers, or remove them when both are empty."""
    rule = rules(session).get(job)
    if job not in JOBS or (minimum or 0) > 50 or pies_per_person == 0:
        raise Problem("Use at most 50 people, and at least 1 pie per person.")
    if not minimum and pies_per_person is None:
        if rule:
            session.delete(rule)
    else:
        rule = rule or StaffingRule(job=job)
        rule.minimum, rule.pies_per_person = minimum or 0, pies_per_person
        session.add(rule)
    session.flush()
