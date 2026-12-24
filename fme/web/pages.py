"""Pages behind the login. Sections with a `phase` in nav.py are placeholders."""
import re

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from fme.models import User
from fme.security import create_token, record_audit
from fme.web import sample_data, today_data
from fme.web.auth import full_url, role_required
from fme.web.nav import SECTIONS

bp = Blueprint("pages", __name__)


@bp.get("/")
def home():
    return redirect(url_for("pages.today" if current_user.role == "manager" else "pages.my_shifts"))


@bp.get("/today")
@role_required("manager")
def today():
    return render_template("today.html", **today_data.today(g.db), **sample_data.today(),
                           dollars=today_data.whole_dollars)


@bp.get("/my-shifts")
@role_required("staff")
def my_shifts():
    return render_template("my_shifts.html")


@bp.get("/more")
def more():
    """Every section the user can open, for phones, where the sidebar is hidden."""
    return render_template("more.html")


def add_placeholder(section):
    @role_required(section.role)
    def view():
        return render_template("coming_soon.html", section=section)
    bp.add_url_rule(section.path, section.name, view)


for _section in SECTIONS:
    if _section.phase:
        add_placeholder(_section)


def staff_page(**values):
    people = g.db.scalars(select(User).where(User.role == "staff").order_by(User.name)).all()
    return render_template("staff.html", people=people, **values)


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
