"""Events and closed days, saved morning briefs, and the manager's notifications."""
from datetime import timedelta

from flask import flash, g, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select

from fme import events as event_rules
from fme.forecast import History
from fme.models import ClosedDay, Event, MorningBrief
from fme.morning import run_morning_check
from fme.notifications import mark_all_read
from fme.shop import shop_today, to_local
from fme.web import forms
from fme.web.auth import role_required
from fme.web.pages import bp
from fme.web.portal import notification_rows

SHOWN_DAYS = 120


# ---------- Events and closed days ----------

def events_page(**_):
    today = shop_today(g.db)
    last = today + timedelta(days=SHOWN_DAYS)
    history = History(g.db, today, today)
    known = {group for item in history.menu for group in history.item(item).groups
             if history.item(item).method == "boosting"}
    coming = [event for events in event_rules.events_between(g.db, today, last).values() for event in events]
    closed = g.db.scalars(select(ClosedDay).where(ClosedDay.day >= today).order_by(ClosedDay.day)).all()
    return render_template("events.html", events=coming, known=known, closed=closed, today=today, last=last,
                           closed_dates={row.day for row in closed}, kinds=event_rules.KIND_LABELS)


@bp.get("/events")
@role_required("manager")
def events():
    return events_page()


@bp.post("/events")
@role_required("manager")
@forms.or_show(events_page)
def add_event():
    event_rules.add_event(g.db, request.form.get("kind"), forms.text("name", 120), forms.day("day", "a day"))
    g.db.commit()
    flash("Event added.")
    return redirect(url_for("pages.events"))


@bp.post("/events/<int:event_id>/delete")
@role_required("manager")
def delete_event(event_id):
    g.db.delete(forms.find(Event, event_id))
    g.db.commit()
    flash("Event removed.")
    return redirect(url_for("pages.events"))


@bp.post("/events/closed")
@role_required("manager")
@forms.or_show(events_page)
def close_day():
    day = forms.day("closed_day", "a day")
    event_rules.close_day(g.db, day, forms.text("reason", 120))
    g.db.commit()
    flash(f"Closed on {forms.show_day(day)}. The forecast and dough plan leave it out.")
    return redirect(url_for("pages.events"))


@bp.post("/events/closed/<int:closed_id>/delete")
@role_required("manager")
def reopen_day(closed_id):
    g.db.delete(forms.find(ClosedDay, closed_id))
    g.db.commit()
    flash("You're open that day again.")
    return redirect(url_for("pages.events"))


# ---------- Morning briefs ----------

@bp.post("/today/check")
@role_required("manager")
def run_check():
    run_morning_check(g.db, shop_today(g.db))
    g.db.commit()
    return redirect(url_for("pages.today"))


@bp.get("/today/briefs")
@role_required("manager")
def briefs():
    rows = g.db.scalars(select(MorningBrief).order_by(MorningBrief.brief_date.desc()).limit(60)).all()
    return render_template("briefs.html", briefs=rows)


@bp.get("/today/briefs/<int:brief_id>")
@role_required("manager")
def brief(brief_id):
    found = forms.find(MorningBrief, brief_id)
    return render_template("brief.html", brief=found, made=to_local(g.db, found.created_at))


# ---------- Notifications ----------

@bp.get("/alerts")
@role_required("manager")
def alerts():
    return render_template("notifications.html", rows=notification_rows(), read_url=url_for("pages.read_alerts"))


@bp.post("/alerts/read")
@role_required("manager")
def read_alerts():
    mark_all_read(g.db, current_user.id)
    g.db.commit()
    return redirect(url_for("pages.alerts"))
