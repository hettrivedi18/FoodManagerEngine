"""Reading form fields, and showing numbers and dates. Bad input raises Problem."""
import re
from datetime import date, datetime
from decimal import Decimal
from functools import wraps

from flask import abort, flash, g, request

from fme.costing import round_half_up
from fme.shop import Problem, show_clock, show_hours


def text(name, limit=200):
    value = request.form.get(name, "").strip()
    if len(value) > limit:
        raise Problem(f"Keep it under {limit} characters.")
    return value


def number(name, label, places=2, required=True):
    """A Decimal that isn't negative, or None if the field is empty."""
    value = request.form.get(name, "").strip().replace(",", "").removeprefix("$").removesuffix("%").strip()
    if not value:
        if required:
            raise Problem(f"Enter {label}.")
        return None
    if not re.fullmatch(r"[0-9]{0,7}(\.[0-9]*)?", value) or value == ".":
        raise Problem(f"{label.capitalize()} must be a number, like 12 or 12.5.")
    if places == 0 and "." in value:
        raise Problem(f"{label.capitalize()} must be a whole number.")
    if len(value.partition(".")[2]) > places:
        raise Problem(f"{label.capitalize()} can have at most {places} decimal places.")
    return Decimal(value)


def whole(name, label, required=True):
    value = number(name, label, places=0, required=required)
    return None if value is None else int(value)


def cents(name, label, required=True):
    value = number(name, label, required=required)
    return None if value is None else int(value * 100)


def day(name, label, required=True):
    value = request.form.get(name, "").strip()
    if not value and not required:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise Problem(f"Choose {label}.") from None


def clock(name, label, required=True):
    value = request.form.get(name, "").strip()
    if not value and not required:
        return None
    try:
        return datetime.strptime(value, "%H:%M").time()
    except ValueError:
        raise Problem(f"Choose {label}.") from None


def moment(name, label):
    try:
        return datetime.strptime(request.form.get(name, ""), "%Y-%m-%dT%H:%M")
    except ValueError:
        raise Problem(f"Choose {label}.") from None


def chosen(model, name, label):
    """The row picked in a form's menu."""
    value = request.form.get(name, "")
    row = g.db.get(model, int(value)) if value.isascii() and value.isdigit() and len(value) < 10 else None
    if row is None:
        raise Problem(f"Choose {label}.")
    return row


def find(model, row_id):
    """A row from this shop, or a 404."""
    row = g.db.get(model, row_id) if row_id is not None else None
    if row is None:
        abort(404)
    return row


def or_show(page):
    """If the view raises Problem, undo its changes and show `page` again with the message.

    `page` gets the view's arguments and returns HTML.
    """
    def decorate(view):
        @wraps(view)
        def checked(*args, **kwargs):
            try:
                return view(*args, **kwargs)
            except Problem as problem:
                g.db.rollback()
                flash(str(problem), "error")
                return page(*args, **kwargs), 400
        return checked
    return decorate


# ---------- Template filters ----------

def show_money(value):
    """Whole cents as dollars: 160600 -> $1,606.00"""
    return f"${Decimal(value) / 100:,.2f}"


def show_quantity(value, places=1):
    """12.0 -> 12, 12.25 -> 12.3 (half-up)"""
    shown = f"{round_half_up(Decimal(value), places):,f}"
    return shown.rstrip("0").rstrip(".") if "." in shown else shown


def show_day(value):
    return f"{value:%a, %b} {value.day}"


def show_time(value):
    return f"{show_day(value)}, {value.hour % 12 or 12}:{value:%M} {'AM' if value.hour < 12 else 'PM'}"


FILTERS = {"money": show_money, "qty": show_quantity, "day": show_day, "moment": show_time,
           "clock": show_clock, "hours": show_hours}
