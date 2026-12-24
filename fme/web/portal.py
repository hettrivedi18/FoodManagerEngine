"""The staff pages. Each one shows only the logged-in person's own records."""
from datetime import timedelta
from functools import wraps

from flask import abort, flash, g, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select

from fme import requests as request_rules
from fme import staff as staff_rules
from fme.models import Document, Notification, Request, Schedule, Shift, StaffProfile
from fme.notifications import mark_all_read
from fme.ny_rules import NOTE, Rules, block, worked
from fme.pay import sick_balance, sick_calls, sick_is_paid, week_pay
from fme.schedule import describe, find_week, monday_of, people, week_shifts
from fme.shop import now_utc, shop_today, to_local
from fme.web import forms
from fme.web.auth import role_required
from fme.web.pages import bp
from fme.web.team import WEEKDAYS, cell, send_document, week_of


def staff_view(view):
    """For staff whose manager has saved their job. The view gets their profile first."""
    @role_required("staff")
    @wraps(view)
    def checked(*args, **kwargs):
        profile = staff_rules.profile_of(g.db, current_user.id)
        if profile is None:
            return render_template("no_profile.html")
        return view(profile, *args, **kwargs)
    return checked


def coming_shifts(profile):
    """Published shifts that haven't ended."""
    return g.db.scalars(
        select(Shift).join(Schedule, Schedule.id == Shift.schedule_id)
        .where(Schedule.status == "published", Shift.staff_profile_id == profile.id, Shift.ends_at > now_utc(g.db))
        .order_by(Shift.starts_at)).all()


@bp.get("/my-shifts")
@staff_view
def my_shifts(profile):
    return my_shifts_page(profile)


def my_shifts_page(profile, **_):
    weeks = {}
    for shift in coming_shifts(profile):
        shown = cell(shift)
        weeks.setdefault(monday_of(shown["start"].date()), []).append(shown)
    return render_template("my_shifts.html", weeks=weeks, this_week=monday_of(shop_today(g.db)), open_shifts=[
        (cell(shift), minutes, asked) for shift, minutes, asked in request_rules.open_shifts(g.db, profile, now_utc(g.db))])


@bp.post("/my-shifts/<int:shift_id>/pick-up")
@staff_view
@forms.or_show(my_shifts_page)
def ask_pickup(profile, shift_id):
    request_rules.ask_pickup(g.db, profile, forms.find(Shift, shift_id), now_utc(g.db))
    g.db.commit()
    flash("Asked. Your manager decides, and you'll get a notification.")
    return redirect(url_for("pages.my_shifts"))


# ---------- Availability ----------

def availability_page(profile):
    return render_template("availability.html", weekdays=WEEKDAYS, saved=staff_rules.availability(g.db, profile))


@bp.get("/availability")
@staff_view
def availability(profile):
    return availability_page(profile)


@bp.post("/availability")
@staff_view
@forms.or_show(availability_page)
def save_availability(profile):
    days = {}
    for weekday, name in enumerate(WEEKDAYS):
        choice = request.form.get(f"can_{weekday}")
        if choice == "all":
            days[weekday] = staff_rules.ALL_DAY
        elif choice == "some":
            days[weekday] = (forms.clock(f"starts_{weekday}", f"a start time for {name}"),
                             forms.clock(f"ends_{weekday}", f"an end time for {name}"))
    staff_rules.set_availability(g.db, profile, days)
    g.db.commit()
    flash("Availability saved.")
    return redirect(url_for("pages.availability"))


# ---------- Requests ----------

def my_requests_page(profile, **_):
    mine = g.db.scalars(select(Request).where(Request.staff_profile_id == profile.id)
                        .order_by(Request.id.desc()).limit(30)).all()
    names = {person.id: user.name for person, user in people(g.db) if user.role == "staff"}
    return render_template(
        "my_requests.html", mine=mine, today=shop_today(g.db), furthest=shop_today(g.db) + request_rules.FURTHEST_OFF, asked=request_rules.asked_of(g.db, profile), names=names,
        coworkers={key: name for key, name in names.items() if key != profile.id},
        shifts=[(shift.id, describe(g.db, shift)) for shift in coming_shifts(profile) if shift.starts_at > now_utc(g.db)],
        sick_minutes=sick_balance(g.db, profile, now_utc(g.db)), summary=lambda ask: request_rules.summary(g.db, ask),
        describe=lambda ask: describe(g.db, ask.shift), who=lambda ask: names.get(ask.staff_profile_id, "A coworker"))


def back_to_requests(message):
    g.db.commit()
    flash(message)
    return redirect(url_for("pages.my_requests"))


@bp.get("/my-requests")
@staff_view
def my_requests(profile):
    return my_requests_page(profile)


@bp.post("/my-requests/sick")
@staff_view
@forms.or_show(my_requests_page)
def call_in_sick(profile):
    request_rules.call_in_sick(g.db, profile, forms.chosen(Shift, "shift_id", "a shift"),
                               forms.text("details", 500), now_utc(g.db))
    return back_to_requests("Your manager can see you're sick and will find cover. Feel better.")


@bp.post("/my-requests/time-off")
@staff_view
@forms.or_show(my_requests_page)
def ask_time_off(profile):
    first = forms.day("first", "a first day")
    request_rules.ask_time_off(g.db, profile, first, forms.day("last", "a last day", required=False) or first,
                               forms.text("details", 500), shop_today(g.db))
    return back_to_requests("Time off requested.")


@bp.post("/my-requests/swap")
@staff_view
@forms.or_show(my_requests_page)
def ask_swap(profile):
    request_rules.ask_swap(
        g.db, profile, forms.chosen(Shift, "shift_id", "a shift"),
        forms.chosen(StaffProfile, "coworker_id", "a coworker"), forms.text("details", 500), now_utc(g.db))
    return back_to_requests("Swap requested. Your coworker answers first, then your manager.")


@bp.post("/my-requests/pay-advance")
@staff_view
@forms.or_show(my_requests_page)
def ask_pay_advance(profile):
    request_rules.ask_pay_advance(g.db, profile, forms.cents("amount", "an amount"), forms.text("details", 500))
    return back_to_requests("Pay advance requested.")


@bp.post("/my-requests/<int:request_id>/answer")
@staff_view
@forms.or_show(my_requests_page)
def answer_swap(profile, request_id):
    """A coworker says yes or no to taking a shift."""
    found = forms.find(Request, request_id)
    if found.coworker_id != profile.id:
        abort(404)
    agree = request.form.get("answer") == "yes"
    request_rules.answer_swap(g.db, profile, found, agree, now_utc(g.db))
    return back_to_requests("Thanks. Your manager decides next." if agree else "Thanks. We told them you can't.")


@bp.post("/my-requests/<int:request_id>/cancel")
@staff_view
@forms.or_show(my_requests_page)
def cancel_request(profile, request_id):
    found = forms.find(Request, request_id)
    if found.staff_profile_id != profile.id:
        abort(404)
    request_rules.cancel(g.db, profile, found)
    return back_to_requests("Request cancelled.")


# ---------- Hours, documents, notifications ----------

@bp.get("/my-hours")
@staff_view
def my_hours(profile):
    monday, rules = week_of(request.args.get("week")), Rules(g.db)
    week = find_week(g.db, monday)
    mine = week_shifts(g.db, monday, Shift.staff_profile_id == profile.id) \
        if week and week.status == "published" else []
    ended = [shift for shift in mine if (shift.sent_home_at or shift.ends_at) <= now_utc(g.db)]
    sick = sum(call.sick_minutes for call in sick_calls(
        g.db, Request.staff_profile_id == profile.id,
        Request.starts_on.between(monday, min(monday + timedelta(days=6), shop_today(g.db)))))
    paid = sick_is_paid(g.db, rules, monday)

    def pay(shifts):
        if profile.hourly_wage_cents is None:
            return None
        return week_pay(rules, profile.hourly_wage_cents, [block(g.db, shift) for shift in shifts], monday,
                        sick if paid else 0)

    return render_template(
        "my_hours.html", week=monday, before=monday - timedelta(days=7), after=monday + timedelta(days=7),
        shifts=[(cell(shift), block(g.db, shift).minutes, shift in ended) for shift in mine],
        worked=worked([block(g.db, shift) for shift in ended]), pay=pay(ended),
        planned=pay(mine) if len(mine) > len(ended) else None, sick_used=sick, sick_paid=paid,
        sick_left=sick_balance(g.db, profile, now_utc(g.db)), wage=profile.hourly_wage_cents, note=NOTE)


@bp.get("/documents")
@staff_view
def documents(profile):
    return render_template("documents.html", documents=staff_rules.documents(g.db, profile))


@bp.get("/documents/<int:document_id>")
@staff_view
def my_document(profile, document_id):
    document = forms.find(Document, document_id)
    if document.staff_profile_id != profile.id:
        abort(404)
    return send_document(document)


def notification_rows():
    """The logged-in person's own, newest first, with the time on the shop's clock."""
    rows = g.db.scalars(select(Notification).where(Notification.user_id == current_user.id)
                        .order_by(Notification.id.desc()).limit(50)).all()
    return [(row, to_local(g.db, row.created_at)) for row in rows]


@bp.get("/notifications")
@role_required("staff")
def notifications():
    return render_template("notifications.html", rows=notification_rows(),
                           read_url=url_for("pages.read_notifications"))


@bp.post("/notifications/read")
@role_required("staff")
def read_notifications():
    mark_all_read(g.db, current_user.id)
    g.db.commit()
    return redirect(url_for("pages.notifications"))
