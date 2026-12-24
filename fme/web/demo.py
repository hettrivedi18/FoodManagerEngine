"""The public demo (PUBLIC_DEMO=true): anyone can try Pizzo, each on a private copy of the demo shop.

Copies start from the clean database that scripts/build_demo.py makes, and are deleted when unused or when
the server restarts. They are tracked in memory, so the demo needs exactly one server process.
PIZZO_DB_URL is ignored here, so the demo can never open a real shop's database.
"""
import os
import pickle
import secrets
import shutil
import sqlite3
import threading
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from flask import (
    Blueprint, abort, current_app, flash, g, has_app_context, redirect, render_template, request, session,
    url_for,
)
from flask_limiter.util import get_remote_address
from flask_login import current_user
from limits import parse
from sqlalchemy import select
from sqlalchemy.pool import NullPool

from fme import forecast
from fme.db import admin_session, make_engine
from fme.models import RestaurantSettings, User
from fme.security import find_user, record_audit
from fme.shop import demo_day
from fme.web.auth import engine, open_shop, public, sign_in, signed_in_too_long, take

MANAGER = "maria@pizzo.example"
MAX_COPIES = 40
KEEP_IDLE = 60 * 60    # seconds until an unused copy is deleted
SPARE_IDLE = 10 * 60   # when all copies are in use, one unused this long makes room
MAX_PAGES = 2560       # of 4 KB each, so one visitor can't fill the disk
MAX_UPLOAD_KB = 250
MAX_MODELS = 64        # kept in memory, instead of 1,024: enough for one shop's nightly tests
STARTS = parse("10 per 10 minutes")   # for each address, apart from the password limits
UPLOADS = parse("6 per hour")         # for each visitor: every saved file trains the models again
ENDED = "Your demo has ended, because it wasn't used for a while or the site restarted. You can start a new one."

# Every form in the app is in one of these lists. One that isn't is blocked.
ALLOWED = {
    "demo.start", "auth.logout",
    "pages.new_order", "pages.new_supplier", "pages.add_to_order", "pages.order_line", "pages.advance_order",
    "pages.delete_order", "pages.save_bill", "pages.pay_bill", "pages.create_deal", "pages.save_deal",
    "pages.deal_go_live", "pages.deal_end", "pages.deal_delete", "pages.add_event", "pages.delete_event",
    "pages.close_day", "pages.reopen_day", "pages.run_check", "pages.read_alerts", "pages.new_complaint",
    "pages.staff_complaint", "pages.save_goals", "pages.save_holidays", "pages.upload_sales",
    "pages.save_sales_upload", "pages.drop_sales_upload", "pages.dough_made", "pages.dough_left",
    "pages.dough_toss", "pages.save_counts", "pages.save_sales", "pages.save_recipe", "pages.ask_pickup",
    "pages.save_availability", "pages.call_in_sick", "pages.ask_time_off", "pages.ask_swap",
    "pages.ask_pay_advance", "pages.answer_swap", "pages.cancel_request", "pages.read_notifications",
    "pages.save_staff_member", "pages.delete_document", "pages.save_staffing_rules", "pages.publish_schedule",
    "pages.schedule_school", "pages.add_shift", "pages.save_shift", "pages.delete_shift", "pages.cover_shift",
    "pages.sent_home", "pages.answer_request",
}
BLOCKED = {
    "auth.forgot_password", "auth.accept_invite", "auth.reset_password", "pages.invite", "pages.staff_link",
    "pages.deactivate_staff", "pages.reactivate_staff", "pages.upload_document",
}

bp = Blueprint("demo", __name__)


class Busy(Exception):
    """Every copy is in use."""


@dataclass
class Copy:
    path: Path
    used_at: float


class Copies:
    """The visitors' databases, by the random token in each visitor's signed cookie."""

    def __init__(self, clean, folder):
        self.clean, self.folder = clean, folder
        self._copies, self._lock = {}, threading.Lock()
        folder.mkdir(exist_ok=True)
        for left_over in folder.glob("*.db*"):  # from before a restart
            left_over.unlink()

    def __len__(self):
        return len(self._copies)

    def start(self):
        """Make a copy and return its token. Raises Busy."""
        with self._lock:
            self._drop_unused()
            if len(self._copies) >= MAX_COPIES:
                longest = min(self._copies, key=lambda token: self._copies[token].used_at)
                if time.time() - self._copies[longest].used_at < SPARE_IDLE:
                    raise Busy
                self._drop(longest)
            token = secrets.token_hex(32)
            path = self.folder / f"{token}.db"
            shutil.copyfile(self.clean, path)
            self._copies[token] = Copy(path, time.time())
            return token

    def find(self, token):
        """The path of the visitor's database, or None if it was deleted."""
        with self._lock:
            self._drop_unused()
            copy = self._copies.get(token)
            if copy is None:
                return None
            copy.used_at = time.time()
            return copy.path

    def drop(self, token):
        with self._lock:
            self._drop(token)

    def _drop_unused(self):
        now = time.time()
        for token in [token for token, copy in self._copies.items() if now - copy.used_at >= KEEP_IDLE]:
            self._drop(token)

    def _drop(self, token):
        copy = self._copies.pop(token, None)
        if copy is not None:
            copy.path.unlink(missing_ok=True)


def make_demo_engine(clean):
    """One engine for everyone, which opens the visitor's own copy, or the clean database read-only.

    An engine for each visitor would take 3 MB each. Never "rwc": a deleted copy must not come back empty.
    """
    def connect():
        copy = g.get("visitor_database") if has_app_context() else None
        if copy is None:
            return sqlite3.connect(f"{clean.as_uri()}?mode=ro", uri=True)
        connection = sqlite3.connect(f"{copy.as_uri()}?mode=rw", uri=True)
        connection.execute(f"PRAGMA max_page_count={MAX_PAGES}")
        return connection
    return make_engine("sqlite://", creator=connect, poolclass=NullPool)


def is_blocked(endpoint, method):
    return endpoint in BLOCKED or (method not in ("GET", "HEAD", "OPTIONS") and endpoint not in ALLOWED)


def check_visitor():
    """Before each request: open the visitor's own copy, and stop what the demo doesn't allow."""
    endpoint = request.endpoint
    if endpoint in (None, "static", "public.deals_json"):
        return None
    if endpoint == "auth.login" and request.method == "POST":  # not counted, so it can't use up any limit
        flash("The demo has no passwords. Choose Try the demo.")
        return redirect(url_for("auth.login"))

    copies, token = current_app.extensions["demo_copies"], session.get("demo_copy")
    if token and signed_in_too_long():
        copies.drop(token)
    path = copies.find(token) if token else None
    if path is not None:
        g.visitor_database = path
    elif endpoint != "demo.start":
        lost_cookie = request.method == "POST" and endpoint not in BLOCKED  # a page left open overnight
        if token or lost_cookie:
            session.clear()
            flash(ENDED)
            return redirect(url_for("auth.login"))

    if is_blocked(endpoint, request.method):
        abort(403, "This is turned off in the public demo.")
    if endpoint == "pages.upload_sales" and not take(UPLOADS, "demo-upload", token):
        abort(429, "That's enough files for now. Try again in an hour.")
    return None


# No CSRF token here: the login page may have been open since before a restart, and there is no account to protect.
@bp.post("/demo")
@public
def start():
    if current_user.is_authenticated:
        return redirect(url_for("pages.home"))
    if not take(STARTS, "demo-start", get_remote_address()):
        abort(429, "Too many demos were started from your network. Try again in 10 minutes.")
    copies = current_app.extensions["demo_copies"]
    try:
        token = copies.start()
    except Busy:
        return render_template("demo_busy.html"), 503, {"Retry-After": str(SPARE_IDLE)}

    g.visitor_database = copies.find(token)
    found = find_user(engine(), MANAGER)
    db = open_shop(found.restaurant_id)
    user = db.get(User, found.id)
    user.session_key = secrets.token_urlsafe(32)
    record_audit(db, user.id, "login", by="public demo")
    db.commit()
    sign_in(user)
    session["demo_copy"] = token
    return redirect(url_for("pages.home"))


def check_clean(demo_engine):
    """Refuse to go public with anything but the made-up shop. Returns the demo's date."""
    with admin_session(demo_engine) as db:
        clocks = db.scalars(select(RestaurantSettings.demo_now)).all()
        if not clocks or None in clocks:
            raise RuntimeError("PUBLIC_DEMO only runs on demo shops. Run: python -m scripts.build_demo")
        if db.scalar(select(User.id).where(User.password_hash.is_not(None)).limit(1)):
            raise RuntimeError("PUBLIC_DEMO needs a database without passwords. Run: python -m scripts.build_demo")
        return demo_day(db)


def init_app(app):
    """Turn the demo on. Refuses to start if anything about it isn't safe to show the public."""
    if app.config["HIDE_DEMO_BANNER"]:
        raise RuntimeError("PUBLIC_DEMO and HIDE_DEMO_BANNER can't both be on: visitors must see the demo banner.")
    if app.debug:
        raise RuntimeError("PUBLIC_DEMO can't run in debug mode.")
    folder = Path(app.config["PUBLIC_DEMO_DIR"]).resolve()
    clean, predictions = folder / "clean.db", folder / "predictions.pickle"
    if not clean.exists() or not predictions.exists():
        raise RuntimeError("The public demo isn't built yet. Run: python -m scripts.build_demo")
    app.extensions["engine"] = make_demo_engine(clean)
    app.config["DEMO_DAY"] = check_clean(app.extensions["engine"])
    app.extensions["demo_copies"] = Copies(clean, folder / "copies")
    forecast.saved = pickle.loads(predictions.read_bytes())  # our own file, made with the database
    forecast.fit = lru_cache(maxsize=MAX_MODELS)(forecast.fit.__wrapped__)
    app.before_request(check_visitor)
    app.register_blueprint(bp)
