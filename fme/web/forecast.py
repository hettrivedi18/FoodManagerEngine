"""The Forecast tab: a day, a week, and past sales from a file."""
from datetime import date, timedelta

from flask import current_app, flash, g, redirect, render_template, request, url_for
from flask_login import current_user

from fme import outlook, sales_import
from fme.events import ask_about_holidays, close_holidays, closed_between, holiday_choices
from fme.forecast import LEARNING_WEEKS, Choice, latest_tests, learning
from fme.models import SalesUpload
from fme.shop import Problem, shop_today
from fme.staffing import rules
from fme.web import forms
from fme.web.auth import role_required
from fme.web.pages import bp
from fme.web.today_data import whole_dollars


def show(template, today, **values):
    """A Forecast page, with what all of them show."""
    asking = ask_about_holidays(g.db, today)
    return render_template(
        template, today=today, last=today + timedelta(days=outlook.DAYS_AHEAD),
        allowed_days=outlook.allowed_days(today),
        learning=learning(g.db, today), needed_weeks=LEARNING_WEEKS, dollars=whole_dollars,
        holidays=holiday_choices(today) if asking else {},
        already_closed=closed_between(g.db, today, today + timedelta(days=366)) if asking else {}, **values)


# ---------- Day and week ----------

def day_page(**_):
    today, status = shop_today(g.db), 200
    day = tomorrow = today + timedelta(days=1)
    if request.args.get("day"):
        try:
            day = date.fromisoformat(request.args["day"])
            outlook.check_day(day, today)
        except Problem as problem:
            flash(str(problem), "error")
            day, status = tomorrow, 400
        except ValueError:
            flash(outlook.allowed_days(today), "error")
            day, status = tomorrow, 400
    return show("forecast_day.html", today, found=outlook.day_outlook(g.db, day, today), staffing_set=bool(rules(g.db)),
                accuracy=outlook.accuracy(g.db, today), before=day - timedelta(days=1),
                after=day + timedelta(days=1)), status


@bp.get("/forecast")
@role_required("manager")
def forecast():
    return day_page()


@bp.get("/forecast/week")
@role_required("manager")
def forecast_week():
    today = shop_today(g.db)
    week = outlook.week_outlook(g.db, today)
    return show("forecast_week.html", today, week=week, accuracy=outlook.accuracy(g.db, today),
                tests=latest_tests(g.db), label=lambda test: Choice(test.method, test.top_down).label,
                top=max((day.expected.total for day in week.days), default=0))


@bp.post("/forecast/holidays")
@role_required("manager")
@forms.or_show(lambda: day_page()[0])
def save_holidays():
    try:
        days = [date.fromisoformat(value) for value in request.form.getlist("holiday")]
    except ValueError:
        raise Problem("Choose holidays from the list.") from None
    close_holidays(g.db, days, shop_today(g.db))
    g.db.commit()
    flash("Saved. You can change closed days in Events & closed days.")
    return redirect(url_for("pages.forecast"))


# ---------- Upload history ----------

def show_file_size(kb):
    return f"{kb // 1024} MB" if kb >= 1024 else f"{kb} KB"


def upload_page(**_):
    today = shop_today(g.db)
    return show("forecast_upload.html", today, trained=outlook.trained_on(g.db, today),
                max_size=show_file_size(current_app.config["MAX_SALES_KB"]), example=today - timedelta(days=1))


@bp.get("/forecast/upload")
@role_required("manager")
def sales_upload():
    return upload_page()


@bp.post("/forecast/upload")
@role_required("manager")
@forms.or_show(upload_page)
def upload_sales():
    file, largest = request.files.get("file"), current_app.config["MAX_SALES_KB"]
    content = file.read() if file else b""
    if len(content) > largest * 1024:
        raise Problem(f"The file must be {show_file_size(largest)} or smaller.")
    upload = sales_import.start(g.db, current_user.id, content, shop_today(g.db))
    g.db.commit()
    return redirect(url_for("pages.sales_preview", upload_id=upload.id))


def preview_page(upload_id):
    upload = forms.find(SalesUpload, upload_id)
    if upload.content is None:  # already saved
        return redirect(url_for("pages.sales_upload"))
    today = shop_today(g.db)
    return show("forecast_preview.html", today, upload=upload, menu=sales_import.menu(g.db),
                preview=sales_import.preview(g.db, upload, today))


@bp.get("/forecast/upload/<int:upload_id>")
@role_required("manager")
def sales_preview(upload_id):
    return preview_page(upload_id)


def _chosen_matching(names):
    """The form's menus, in the order of the file's names. One left on "Choose" stays unmatched."""
    found = {}
    for number, name in enumerate(names):
        value = request.form.get(f"match_{number}", "")
        if value == "skip":
            found[name] = None
        elif value.isascii() and value.isdigit() and len(value) < 10:
            found[name] = int(value)
    return found


@bp.post("/forecast/upload/<int:upload_id>")
@role_required("manager")
@forms.or_show(preview_page)
def save_sales_upload(upload_id):
    upload, today = forms.find(SalesUpload, upload_id), shop_today(g.db)
    if upload.content is None:
        return redirect(url_for("pages.sales_upload"))
    seen = sales_import.preview(g.db, upload, today)
    matching = _chosen_matching(seen.names)
    if matching != seen.matching:  # show the new numbers before anything is saved
        sales_import.set_matching(g.db, upload, matching)
        g.db.commit()
        flash("Matching updated. Check the numbers, then save.")
        return redirect(url_for("pages.sales_preview", upload_id=upload.id))
    weekdays = set(request.form.getlist("closed_weekday"))
    closed = [day for day in seen.missing
              if day.isoformat() in request.form.getlist("closed") or str(day.weekday()) in weekdays]
    sales_import.save(g.db, upload, closed, current_user.id, today)
    g.db.commit()
    weeks = learning(g.db, today)
    days, first, last = outlook.trained_on(g.db, today)
    flash(f"Trained on {days} day{'s' if days != 1 else ''} ({outlook.show_span(first, last)}). "
          + ("Ready." if weeks is None else f"Learning: {weeks} of {LEARNING_WEEKS} weeks of data."))
    return redirect(url_for("pages.sales_upload"))


@bp.post("/forecast/upload/<int:upload_id>/delete")
@role_required("manager")
def drop_sales_upload(upload_id):
    upload = forms.find(SalesUpload, upload_id)
    if upload.content is not None:
        g.db.delete(upload)
        g.db.commit()
        flash("Upload canceled. Nothing was saved.")
    return redirect(url_for("pages.sales_upload"))
