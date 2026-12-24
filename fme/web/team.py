"""The manager's Staff, Schedule and Requests pages, and the sidebar badges."""
import re
from datetime import date, timedelta

from flask import Response, abort, current_app, flash, g, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from fme import requests as request_rules
from fme import schedule as shifts
from fme import staff as staff_rules
from fme import staffing
from fme.models import Document, Request, Shift, StaffProfile, User
from fme.notifications import unread
from fme.ny_rules import NOTE, Rules, below_minimum
from fme.pay import sick_balance, sick_is_paid
from fme.security import create_token, record_audit
from fme.shop import Problem, now_utc, shop_today, to_local
from fme.web import forms
from fme.web.auth import full_url, role_required
from fme.web.pages import bp


def allow_uploads():
    """Every other form stays under the app's small size limit."""
    largest = {"pages.upload_document": staff_rules.MAX_FILE_MB * 1024,
               "pages.upload_sales": current_app.config["MAX_SALES_KB"]}
    if request.endpoint in largest:  # up to 1 MB more, so a file that is a bit too big gets a clear message
        size = largest[request.endpoint]
        request.max_content_length = (size + min(size, 1024)) * 1024


def badges():
    """What's waiting, by section name."""
    if current_user.role == "manager":
        return {"requests": request_rules.waiting_count(g.db), "alerts": unread(g.db, current_user.id)}
    profile = staff_rules.profile_of(g.db, current_user.id)
    return {"notifications": unread(g.db, current_user.id),
            "my_requests": len(request_rules.asked_of(g.db, profile)) if profile else 0}


def week_of(value):
    """The Monday of a date in the address, or of today."""
    try:
        day = date.fromisoformat(value or "")
        if not 2020 <= day.year <= 2100:
            raise ValueError
    except ValueError:
        day = shop_today(g.db)
    return shifts.monday_of(day)


# ---------- Staff ----------

def staff_page(**values):
    people = g.db.execute(
        select(User, StaffProfile).outerjoin(StaffProfile, StaffProfile.user_id == User.id)
        .order_by(User.active.desc(), User.name)).all()
    return render_template("staff.html", people=people, jobs=shifts.JOB_LABELS, **values)


def make_link(user):
    """Save and return a link: a reset for people with a password, otherwise an invite."""
    purpose = "reset" if user.password_hash else "invite"
    token = create_token(g.db, user, purpose)
    record_audit(g.db, current_user.id, f"{purpose}_link_created", for_user_id=user.id)
    g.db.commit()
    return full_url("auth.reset_password" if purpose == "reset" else "auth.accept_invite", token=token)


@bp.get("/staff")
@role_required("manager")
def staff():
    return staff_page()


@bp.post("/staff/invite")
@role_required("manager")
def invite():
    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip().lower()
    if not 0 < len(name) <= 120 or len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        flash("Enter a name and a valid email.", "error")
        return staff_page(), 400
    user = User(name=name, email=email, role="staff")
    g.db.add(user)
    try:
        g.db.flush()
    except IntegrityError:
        g.db.rollback()
        flash("That email already has an account.", "error")
        return staff_page(), 400
    return staff_page(link=make_link(user), link_for=user)


@bp.post("/staff/<int:user_id>/link")
@role_required("manager")
def staff_link(user_id):
    user = g.db.get(User, user_id)
    if user is None or user.role != "staff" or not user.active:
        abort(404)
    return staff_page(link=make_link(user), link_for=user)


def member_page(user_id, **_):
    user = forms.find(User, user_id)
    profile = staff_rules.profile_of(g.db, user.id)
    return render_template(
        "staff_edit.html", person=user, profile=profile, jobs=shifts.JOB_LABELS, note=NOTE,
        minimum=Rules(g.db).minimum_wage(shop_today(g.db)), weekdays=WEEKDAYS,
        availability=staff_rules.availability(g.db, profile) if profile else {},
        documents=staff_rules.documents(g.db, profile) if profile else [],
        sick_minutes=sick_balance(g.db, profile, now_utc(g.db)) if profile else 0,
        sick_paid=sick_is_paid(g.db, Rules(g.db), shop_today(g.db)), max_mb=staff_rules.MAX_FILE_MB)


WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


@bp.get("/staff/<int:user_id>")
@role_required("manager")
def staff_member(user_id):
    return member_page(user_id)


@bp.post("/staff/<int:user_id>")
@role_required("manager")
@forms.or_show(member_page)
def save_staff_member(user_id):
    user = forms.find(User, user_id)
    wage = forms.cents("wage", "an hourly wage", required=False)
    staff_rules.save_profile(g.db, user, current_user.id, request.form.get("job"),
                             request.form.getlist("also_jobs"), wage, "minor" in request.form, shop_today(g.db))
    g.db.commit()
    flash(f"{user.name} saved.")
    rules, today = Rules(g.db), shop_today(g.db)
    if wage is not None and below_minimum(rules, wage, today):
        flash(f"This wage is under the ${rules.minimum_wage(today)} minimum. {NOTE}", "error")
    return redirect(url_for("pages.staff_member", user_id=user.id))


@bp.post("/staff/<int:user_id>/deactivate")
@role_required("manager")
@forms.or_show(member_page)
def deactivate_staff(user_id):
    user = forms.find(User, user_id)
    opened = staff_rules.deactivate(g.db, user, current_user.id)
    g.db.commit()
    flash(f"{user.name} is deactivated and logged out." + (f" {opened} shifts are open now." if opened else ""))
    return redirect(url_for("pages.staff_member", user_id=user_id))


@bp.post("/staff/<int:user_id>/reactivate")
@role_required("manager")
@forms.or_show(member_page)
def reactivate_staff(user_id):
    user = forms.find(User, user_id)
    staff_rules.reactivate(g.db, user, current_user.id)
    g.db.commit()
    flash(f"{user.name} is active again.")
    return redirect(url_for("pages.staff_member", user_id=user_id))


@bp.post("/staff/<int:user_id>/documents")
@role_required("manager")
@forms.or_show(member_page)
def upload_document(user_id):
    profile = staff_rules.profile_of(g.db, forms.find(User, user_id).id)
    if profile is None:
        raise Problem("Save this person's job first.")
    file = request.files.get("file")
    staff_rules.add_document(g.db, profile, forms.text("name", 120), file.read() if file else b"")
    g.db.commit()
    flash("Document shared.")
    return redirect(url_for("pages.staff_member", user_id=user_id))


def send_document(document):
    """Always a download, so a file can't run as a page of this site."""
    ending = {"application/pdf": "pdf", "image/png": "png", "image/jpeg": "jpg"}[document.content_type]
    reply = Response(document.content, content_type=document.content_type)
    name = re.sub(r"[^A-Za-z0-9 _-]", "", document.name).strip() or "document"
    reply.headers.set("Content-Disposition", "attachment", filename=f"{name}.{ending}")
    return reply


@bp.get("/staff/documents/<int:document_id>")
@role_required("manager")
def staff_document(document_id):
    return send_document(forms.find(Document, document_id))


@bp.post("/staff/documents/<int:document_id>/delete")
@role_required("manager")
def delete_document(document_id):
    document = forms.find(Document, document_id)
    user_id = g.db.get(StaffProfile, document.staff_profile_id).user_id
    g.db.delete(document)
    g.db.commit()
    flash("Document deleted.")
    return redirect(url_for("pages.staff_member", user_id=user_id))


# ---------- Schedule ----------

def cell(shift):
    """A shift as the templates show it."""
    start, end = to_local(g.db, shift.starts_at), to_local(g.db, shift.ends_at)
    return {"id": shift.id, "job": shifts.JOB_LABELS[shift.job], "start": start, "end": end,
            "left": to_local(g.db, shift.sent_home_at) if shift.sent_home_at else None,
            "needs_cover": shift.staff_profile_id is None and shift.called_out_id is not None}


def schedule_page(**_):
    monday = week_of(request.values.get("week"))
    job = request.args.get("job") if request.args.get("job") in shifts.JOB_LABELS else None
    view, today = shifts.week_view(g.db, monday, job), shop_today(g.db)
    picked = request.args.get("day", "")
    if picked not in [day.isoformat() for day in view.days]:
        picked = (today if today in view.days else monday).isoformat()
    return render_template("schedule.html", staffing=staffing.suggestions(g.db, view.days, today), week=view, jobs=shifts.JOB_LABELS, job=job, cell=cell, today=today,
                           picked=date.fromisoformat(picked), before=monday - timedelta(days=7),
                           after=monday + timedelta(days=7), note=NOTE)


@bp.get("/schedule")
@role_required("manager")
def schedule():
    return schedule_page()


def staffing_page(**_):
    return render_template("staffing.html", jobs=shifts.JOB_LABELS, rules=staffing.rules(g.db))


@bp.get("/schedule/staffing")
@role_required("manager")
def staffing_rules():
    return staffing_page()


@bp.post("/schedule/staffing")
@role_required("manager")
@forms.or_show(staffing_page)
def save_staffing_rules():
    for job, label in shifts.JOB_LABELS.items():
        staffing.set_rule(g.db, job, forms.whole(f"minimum_{job}", f"{label} minimum", required=False),
                          forms.whole(f"pies_{job}", f"{label} pies per person", required=False))
    g.db.commit()
    flash("Saved. The schedule suggests extra people from these numbers.")
    return redirect(url_for("pages.schedule"))


@bp.post("/schedule/publish")
@role_required("manager")
@forms.or_show(schedule_page)
def publish_schedule():
    monday = week_of(request.form.get("week"))
    shifts.publish(g.db, monday, current_user.id, now_utc(g.db))
    g.db.commit()
    flash("Schedule published. Staff can see it now.")
    return redirect(url_for("pages.schedule", week=monday))


@bp.post("/schedule/school")
@role_required("manager")
def schedule_school():
    monday = week_of(request.form.get("week"))
    shifts.ensure_week(g.db, monday).school_out = "school_out" in request.form
    g.db.commit()
    return redirect(url_for("pages.schedule", week=monday))


def shift_page(shift_id=None):
    shift = forms.find(Shift, shift_id) if shift_id is not None else None
    if shift:
        shown = cell(shift)
        values = {"staff_profile_id": shift.staff_profile_id or "", "job": shift.job, "day": shown["start"].date(),
                  "starts": f"{shown['start']:%H:%M}", "ends": f"{shown['end']:%H:%M}",
                  "break_minutes": shift.break_minutes}
    else:
        person = g.db.get(StaffProfile, request.args.get("staff", type=int) or 0)
        values = {"staff_profile_id": person.id if person else "", "job": person.job if person else request.args.get("job", ""),
                  "day": request.args.get("day", ""), "starts": "", "ends": "", "break_minutes": 0}
    values.update({name: request.form[name] for name in values if name in request.form})
    gone = g.db.get(StaffProfile, shift.called_out_id) if shift and shift.called_out_id else None
    people = shifts.people(g.db)
    if shift and shift.staff_profile_id and shift.staff_profile_id not in [profile.id for profile, _ in people]:
        profile = g.db.get(StaffProfile, shift.staff_profile_id)
        people = [*people, (profile, profile.user)]
    return render_template(
        "shift_edit.html", shift=shift, shown=cell(shift) if shift else None, values=values, people=people,
        jobs=shifts.JOB_LABELS, called_out=gone, note=NOTE,
        covers=shifts.covers(g.db, shift) if shift and shift.staff_profile_id is None else [],
        started=shift is not None and shift.starts_at <= now_utc(g.db) and shift.schedule.status == "published")


def save_shift_form(shift):
    profile = None
    if request.form.get("staff_profile_id"):
        profile = forms.chosen(StaffProfile, "staff_profile_id", "a person")
    return shifts.save_shift(
        g.db, shift, profile, request.form.get("job"), forms.day("day", "a day"),
        forms.clock("starts", "a start time"), forms.clock("ends", "an end time"),
        forms.whole("break_minutes", "break minutes", required=False) or 0, current_user.id, now_utc(g.db))


def to_shift_week(shift):
    day = to_local(g.db, shift.starts_at).date()
    return redirect(url_for("pages.schedule", week=shifts.monday_of(day), day=day))


@bp.get("/schedule/shifts/new")
@role_required("manager")
def new_shift():
    return shift_page()


@bp.post("/schedule/shifts/new")
@role_required("manager")
@forms.or_show(shift_page)
def add_shift():
    shift = save_shift_form(None)
    g.db.commit()
    return to_shift_week(shift)


@bp.get("/schedule/shifts/<int:shift_id>")
@role_required("manager")
def shift(shift_id):
    return shift_page(shift_id)


@bp.post("/schedule/shifts/<int:shift_id>")
@role_required("manager")
@forms.or_show(shift_page)
def save_shift(shift_id):
    saved = save_shift_form(forms.find(Shift, shift_id))
    g.db.commit()
    return to_shift_week(saved)


@bp.post("/schedule/shifts/<int:shift_id>/delete")
@role_required("manager")
def delete_shift(shift_id):
    found = forms.find(Shift, shift_id)
    back = to_shift_week(found)
    shifts.delete_shift(g.db, found)
    g.db.commit()
    flash("Shift deleted.")
    return back


@bp.post("/schedule/shifts/<int:shift_id>/cover")
@role_required("manager")
@forms.or_show(shift_page)
def cover_shift(shift_id):
    found, profile = forms.find(Shift, shift_id), forms.chosen(StaffProfile, "staff_profile_id", "a person")
    shifts.cover(g.db, found, profile, current_user.id, now_utc(g.db))
    g.db.commit()
    flash(f"{profile.user.name} has the shift.")
    return to_shift_week(found)


@bp.post("/schedule/shifts/<int:shift_id>/sent-home")
@role_required("manager")
@forms.or_show(shift_page)
def sent_home(shift_id):
    found = forms.find(Shift, shift_id)
    shifts.send_home(g.db, found, forms.clock("left_at", "when they left"),
                     forms.whole("break_taken", "break minutes", required=False) or 0, now_utc(g.db))
    g.db.commit()
    flash("Saved. Call-in pay is worked out on the schedule.")
    return to_shift_week(found)


# ---------- Requests ----------

def pickup(ask):
    """(their week with the shift, None), or (None, why they can't take it now)."""
    try:
        return shifts.check_cover(g.db, ask.shift, g.db.get(StaffProfile, ask.staff_profile_id)), None
    except Problem as problem:
        return None, str(problem)


def requests_page(**_):
    waiting, with_coworker, answered = request_rules.for_manager(g.db)
    covers = {ask.id: shifts.covers(g.db, ask.shift)[:3] for ask, _ in waiting
              if ask.kind == "sick" and ask.shift and ask.shift.staff_profile_id is None}
    names = {profile.id: profile.user.name for profile in g.db.scalars(select(StaffProfile))}
    return render_template("requests.html", pending=waiting, with_coworker=with_coworker, answered=answered,
                           covers=covers, pickups={ask.id: pickup(ask) for ask, _ in waiting if ask.kind == "pickup"}, names=names, summary=lambda ask: request_rules.summary(g.db, ask))


@bp.get("/requests")
@role_required("manager")
def requests():
    return requests_page()


@bp.post("/requests/<int:request_id>")
@role_required("manager")
@forms.or_show(requests_page)
def answer_request(request_id):
    found, answer = forms.find(Request, request_id), request.form.get("answer")
    if answer not in ("approve", "deny"):
        raise Problem("Choose approve or deny.")
    request_rules.decide(g.db, found, answer == "approve", current_user.id, now_utc(g.db))
    g.db.commit()
    flash("Marked seen." if found.kind == "sick" else f"Request {found.status}.")
    return redirect(url_for("pages.requests"))
