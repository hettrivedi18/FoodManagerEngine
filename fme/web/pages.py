"""Pages behind the login. Sections with a `phase` in nav.py are placeholders."""
from flask import Blueprint, g, redirect, render_template, url_for
from flask_login import current_user

from fme.web import sample_data, today_data
from fme.web.auth import role_required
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
