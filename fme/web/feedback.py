"""Complaints and Goals."""
from flask import flash, g, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select

from fme import complaints as complaint_rules
from fme import goals as goal_rules
from fme.models import Complaint, Goal, User
from fme.shop import shop_now, shop_today, to_local
from fme.web import forms
from fme.web.auth import role_required
from fme.web.pages import bp


def complaint_choices():
    return {"kinds": complaint_rules.KIND_LABELS, "channels": complaint_rules.CHANNEL_LABELS,
            "now": shop_now(g.db).strftime("%Y-%m-%dT%H:%M")}


def save_complaint():
    complaint_rules.log_complaint(
        g.db, current_user.id, request.form.get("kind"), request.form.get("channel"),
        forms.moment("happened_at", "when it happened"), forms.text("note", 1000))
    g.db.commit()
    flash("Complaint saved.")


def complaints_page():
    rows = g.db.execute(
        select(Complaint, User.name).join(User, User.id == Complaint.user_id)
        .order_by(Complaint.happened_at.desc()).limit(50)).all()
    return render_template(
        "complaints.html", **complaint_choices(), repeats=complaint_rules.repeats(g.db, shop_today(g.db)),
        complaints=[(row, name, to_local(g.db, row.happened_at)) for row, name in rows])


@bp.get("/complaints")
@role_required("manager")
def complaints():
    return complaints_page()


@bp.post("/complaints")
@role_required("manager")
@forms.or_show(complaints_page)
def new_complaint():
    save_complaint()
    return redirect(url_for("pages.complaints"))


def log_complaint_page():
    return render_template("log_complaint.html", **complaint_choices())


@bp.get("/log-complaint")
@role_required("staff")
def log_complaint():
    return log_complaint_page()


@bp.post("/log-complaint")
@role_required("staff")
@forms.or_show(log_complaint_page)
def staff_complaint():
    save_complaint()
    return redirect(url_for("pages.log_complaint"))


def goals_page():
    return render_template("goals.html", labels=goal_rules.LABELS,
                           goals={goal.metric: goal for goal in g.db.scalars(select(Goal))})


@bp.get("/goals")
@role_required("manager")
def goals():
    return goals_page()


@bp.post("/goals")
@role_required("manager")
@forms.or_show(goals_page)
def save_goals():
    for metric, label in goal_rules.LABELS.items():
        goal_rules.set_goal(g.db, metric, request.form.get(f"period_{metric}"),
                            forms.number(metric, f"{label.lower()} goal", required=False))
    g.db.commit()
    flash("Goals saved.")
    return redirect(url_for("pages.goals"))
