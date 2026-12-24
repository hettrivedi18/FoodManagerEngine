"""The Morning Check: what the manager needs to know today.

checks() only reads. run_morning_check() saves its lines as the day's brief and tells the managers;
it changes nothing else. A line's button opens a page or a form that the manager confirms.
"""
from datetime import datetime, time, timedelta

from sqlalchemy import func, select

from fme import bills as bill_rules
from fme.complaints import CHANNEL_LABELS, KIND_LABELS, repeats
from fme.deals import live_deals
from fme.dough import dough_plan, freshness, open_batches
from fme.events import closed_between
from fme.forecast import forecast
from fme.goals import results
from fme.inventory import shortages
from fme.models import (
    Bill, Complaint, DailySale, InventoryCount, MorningBrief, Request, Schedule, Shift, StaffProfile, User,
)
from fme.notifications import notify
from fme.requests import waiting_count
from fme.schedule import JOB_LABELS, covers, describe, monday_of, week_shifts, week_view
from fme.shop import now_utc, show_day, show_quantity, show_size, shop_today, to_utc
from fme.staffing import suggestions

LOOK_AHEAD = 4   # days of events to mention
STAFF_DAYS = 3   # today and the next two
COUNT_EVERY = 3  # days without a count before it's flagged
ENDING_SOON = 3
TONES = ("tomato", "saffron", "basil", "lake")  # most urgent first


def line(key, tone, title, text="", action=None, section=None, add=None, **link):
    """`key` recognizes the same line later. `section` and `link` make the button's address;
    `add` is (ingredient id, packs) for an Add to order button."""
    return {"key": key, "tone": tone, "title": title, "text": text, "action": action, "section": section,
            "link": link, "add": add}


def checks(session, today):
    plan = dough_plan(session, today)
    found = [entry for check in (
        call_outs, missing_data, lambda *_: low_stock(session, today, plan), old_dough,
        lambda *_: tonights_dough(plan), coming_days, staffing, schedule_warnings, bills_due, deals_running,
        complaints, requests_waiting, goals) for entry in check(session, today)]
    return sorted(found, key=lambda entry: TONES.index(entry["tone"]))


def call_outs(session, today):
    start = to_utc(session, datetime.combine(today, time()))
    for shift, name in session.execute(
            select(Shift, User.name).join(StaffProfile, StaffProfile.id == Shift.called_out_id)
            .join(User, User.id == StaffProfile.user_id).join(Schedule, Schedule.id == Shift.schedule_id)
            .where(Shift.staff_profile_id.is_(None), Shift.starts_at >= start,
                   Shift.ends_at > now_utc(session), Schedule.status == "published").order_by(Shift.starts_at)):
        free = len(covers(session, shift))
        yield line(f"call-out:{shift.id}", "tomato", f"{name} called in sick.",
                   f"{describe(session, shift)}. {free or 'No'} available cover{'' if free == 1 else 's'}.",
                   "Find cover", "shift", shift_id=shift.id)


def missing_data(session, today):
    yesterday = today - timedelta(days=1)
    entered = session.scalar(select(DailySale.id).where(DailySale.sold_on == yesterday).limit(1))
    if not entered and not closed_between(session, yesterday, yesterday):
        yield line(f"no-sales:{yesterday}", "saffron", "No sales entered for yesterday.",
                   "The forecast, goals and stock need them.", "Enter sales", "inventory", sold_on=str(yesterday))
    counted = session.scalar(select(func.max(InventoryCount.counted_on)).where(InventoryCount.counted_on <= today))
    if counted is None:
        yield line("no-count", "saffron", "No inventory count yet.", "Count once to see what you have.",
                   "Count stock", "inventory")
    elif (today - counted).days >= COUNT_EVERY:
        when = f"{counted:%A}" if (today - counted).days < 7 else show_day(counted)
        yield line("no-count", "saffron", f"No inventory count since {when}.", "Stock numbers drift without one.",
                   "Count stock", "inventory")


def low_stock(session, today, plan):
    by = plan.for_day
    for short in shortages(session, today, by):
        item = short.ingredient
        yield line(f"stock:{item.id}", "tomato", f"{item.name} is short for {by:%A}.",
                   f"{show_quantity(short.have)} {item.unit} on hand, {show_quantity(short.need)} {item.unit} needed."
                   .replace(" each", ""), "Add to order", add=[item.id, short.packs])
    if plan.packs:
        yield line(f"stock:{plan.flour.id}", "tomato", "Flour is short for tonight's dough.",
                   f"{plan.have_lb} lb on hand, {plan.need_lb} lb needed.", "Add to order",
                   add=[plan.flour.id, plan.packs])


def old_dough(session, today):
    batches = [(batch, freshness(batch, today)) for batch in open_batches(session)]
    for state, tone, what, text in (
            ("old", "tomato", "are past 3 days", "Toss them, or mark them used."),
            ("today", "saffron", "expire today", "Use them first today.")):
        balls = sum(batch.balls_left for batch, now in batches if now == state)
        if balls:
            yield line(f"dough-{state}", tone, f"{balls} dough balls {what}.", text, "See dough", "dough")


def tonights_dough(plan):
    if plan.closed:
        yield line("dough", "lake", "No dough to make tonight.", f"You're {plan.closed}.", "See dough plan", "dough")
    make = " + ".join(f"{count} {show_size(size)}" for size, count in plan.to_make.items() if count)
    if make:
        yield line("dough", "basil", f"Make {make} dough balls tonight", f"for {plan.day_names}.",
                   "See dough plan", "dough")


def coming_days(session, today):
    """Closed days, and days that events change. Deals have their own line."""
    days = [today + timedelta(days=n) for n in range(LOOK_AHEAD + 1)]
    for day, expected in forecast(session, days, today).items():
        when = "today" if day == today else f"{day:%A}"
        if expected.closed:
            yield line(f"day:{day}", "lake", f"You're closed {when}: {expected.closed}.")
        elif expected.event_why:
            yield line(f"day:{day}", "saffron", f"{when.capitalize()}: {'; '.join(expected.event_why)}.",
                       f"About {expected.total} pies expected.", "See events", "events")
        if expected.not_counted:
            yield line(f"not-counted:{day}", "lake", f"{', '.join(expected.not_counted)} ({when}) isn't in the forecast.",
                       "No past sales like it to learn from.", "See events", "events")


def staffing(session, today):
    days = [today + timedelta(days=n) for n in range(STAFF_DAYS)]
    found = suggestions(session, days, today)
    if found:
        text = "; ".join(f"{day:%a} " + ", ".join(f"+{each.extra} {JOB_LABELS[each.job].lower()}" for each in short)
                         for day, (_, short) in found.items())
        first = next(iter(found))
        yield line("staff", "saffron", "You may need more people:", f"{text}.", "See schedule", "schedule",
                   week=str(monday_of(first)), day=str(first))


def schedule_warnings(session, today):
    for monday, name in ((monday_of(today), "this week"), (monday_of(today) + timedelta(days=7), "next week")):
        rows = [row for row in week_view(session, monday).rows if row.warnings] if week_shifts(session, monday) else []
        count = sum(len(row.warnings) for row in rows)
        if count:
            first = rows[0].warnings[0]
            yield line(f"rules:{monday}", "saffron", f"{count} schedule warning{'s' if count > 1 else ''} {name}.",
                       f"{rows[0].profile.user.name}: {first.rule.lower()}, {first.text}.", "See schedule", "schedule",
                       week=str(monday))


def bills_due(session, today):
    for bill in session.scalars(select(Bill).where(Bill.paid_on.is_(None)).order_by(Bill.due_on)):
        state = bill_rules.status(bill, today)
        if state in ("overdue", "due soon"):
            yield line(f"bill:{bill.id}", "tomato" if state == "overdue" else "saffron",
                       f"{bill.supplier.name} bill ${bill.total_cents / 100:,.2f} "
                       f"{'was' if state == 'overdue' else 'is'} due {show_day(bill.due_on)}.", "", "See bills", "bills")


def deals_running(session, today):
    for deal in live_deals(session, today):
        days = (deal.ends_on - today).days
        ends = "today" if not days else f"{deal.ends_on:%A}" if days < 7 else show_day(deal.ends_on)
        yield line(f"deal:{deal.id}", "saffron" if days <= ENDING_SOON else "lake", f'"{deal.title}" ends {ends}.',
                   "", "See deals", "deals")


def complaints(session, today):
    first, last = (to_utc(session, datetime.combine(day, time())) for day in (today - timedelta(days=1), today))
    new = session.scalars(select(Complaint).where(Complaint.happened_at >= first, Complaint.happened_at < last)
                          .order_by(Complaint.happened_at)).all()
    if new:
        each = ", ".join(f"{KIND_LABELS[row.kind].lower()} ({CHANNEL_LABELS[row.channel].lower()})" for row in new)
        yield line("complaints-new", "lake", f"{len(new)} complaint{'s' if len(new) > 1 else ''} yesterday:",
                   f"{each}.", "View complaints", "complaints")
    for count, label, pattern in repeats(session, today):
        yield line(f"complaints:{label}", "lake",
                   f'{count} "{label.lower()}" complaints this week' + ("," if pattern else "."),
                   f"{pattern}." if pattern else "", "View complaints", "complaints")


def requests_waiting(session, today):
    count = waiting_count(session)
    if count:
        kinds = session.scalar(select(func.count()).select_from(Request).where(
            Request.status == "pending", Request.kind == "sick"))
        yield line("requests", "saffron", f"{count} staff request{'s' if count > 1 else ''} waiting.",
                   f"{kinds} {'is a sick call' if kinds == 1 else 'are sick calls'}." if kinds else "",
                   "See requests", "requests")


def goals(session, today):
    """Yesterday: sales $2,140 (goal $2,000 ✓), food cost 27% (goal 26% ✗)."""
    parts = []
    for result in results(session, today):
        if result.value is None:
            continue
        def show(value, result=result):
            return f"{show_quantity(value)}%" if result.percent else f"${show_quantity(value, 0)}"
        week = ", 7 days" if result.goal.period == "week" else ""
        parts.append((result.hit, f"{result.name.lower()} {show(result.value)} "
                                  f"(goal {show(result.goal.target)}{week} {'✓' if result.hit else '✗'})"))
    if parts:
        yield line("goals", "basil" if all(hit for hit, _ in parts) else "saffron", "Yesterday:",
                   ", ".join(text for _, text in parts) + ".", "See goals", "goals")


# ---------- Saved briefs ----------

def find_brief(session, day):
    return session.scalar(select(MorningBrief).where(MorningBrief.brief_date == day))


def latest_brief(session):
    """The newest saved brief as plain text, for the MCP tool."""
    brief = session.scalar(select(MorningBrief).order_by(MorningBrief.brief_date.desc()).limit(1))
    if brief is None:
        return {"message": "The Morning Check hasn't run yet."}
    return {"date": brief.brief_date.isoformat(), "is_today": brief.brief_date == shop_today(session),
            "lines": [f"{entry['title']} {entry['text']}".strip() for entry in brief.lines]}


def run_morning_check(session, today):
    """Save today's brief and tell the managers. Returns the saved one if it already ran."""
    brief = find_brief(session, today)
    if brief:
        return brief
    lines = checks(session, today)
    brief = MorningBrief(brief_date=today, lines=lines, created_at=now_utc(session))
    session.add(brief)
    urgent = sum(entry["tone"] == "tomato" for entry in lines)
    for user_id in session.scalars(select(User.id).where(User.role == "manager", User.active)):
        notify(session, user_id, f"Your morning brief is ready: {len(lines)} things to know"
                                 + (f", {urgent} urgent." if urgent else "."))
    session.flush()
    return brief


def compare(saved, now):
    """Today's saved lines with what changed since: each line gets `state` 'done', 'new' or ''."""
    current, before = {entry["key"]: entry for entry in now}, {entry["key"] for entry in saved}
    fresh = [{**entry, "state": "new"} for entry in now if entry["key"] not in before]
    kept = [{**current[entry["key"]], "state": ""} for entry in saved if entry["key"] in current]
    return fresh + kept + [{**entry, "state": "done"} for entry in saved if entry["key"] not in current]
