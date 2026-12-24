"""Login, one-time links, roles and rate limits."""
import secrets
import time
from functools import wraps

from flask import (
    Blueprint, abort, current_app, flash, g, redirect, render_template, request, session, url_for,
)
from flask_limiter.util import get_remote_address
from flask_login import LoginManager, UserMixin, current_user, login_user, logout_user
from limits import parse

from fme.db import shop_session
from fme.mail import send_mail
from fme.models import User
from fme.security import (
    create_token, find_token, find_user, password_matches, password_problem, record_audit, use_token,
)

bp = Blueprint("auth", __name__)
login_manager = LoginManager()

PER_MINUTE = parse("5 per minute")
PER_HOUR = parse("3 per hour")
RESET_REPLY = "If that email has an account, we sent a reset link."


class SignedIn(UserMixin):
    """The logged-in user, as `current_user`."""

    def __init__(self, user):
        self.id = user.id
        self.name = user.name
        self.role = user.role
        self.restaurant_id = user.restaurant_id
        self.session_key = user.session_key

    @property
    def initials(self):
        return "".join(word[0] for word in self.name.split()[:2]).upper()

    def get_id(self):
        return f"{self.restaurant_id}:{self.id}:{self.session_key}"


def engine():
    return current_app.extensions["engine"]


def open_shop(restaurant_id):
    """Start this request's database session, limited to one restaurant."""
    close_shop()
    g.db = shop_session(engine(), restaurant_id)
    return g.db


def close_shop(_error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def signed_in_too_long():
    from fme.web import SESSION_HOURS

    return time.time() - session.get("login_at", 0) > SESSION_HOURS * 3600


@login_manager.user_loader
def load_user(cookie_id):
    if signed_in_too_long():
        return None
    restaurant_id, user_id, key = cookie_id.split(":", 2)
    user = open_shop(int(restaurant_id)).get(User, int(user_id))
    if user is None or not user.active or not user.session_key:
        return None
    return SignedIn(user) if secrets.compare_digest(user.session_key, key) else None


def public(view):
    """Let people open this page without logging in."""
    view.is_public = True
    return view


def role_required(*roles):
    def decorate(view):
        @wraps(view)
        def checked(*args, **kwargs):
            if current_user.role not in roles:
                abort(403, "Your account can't open this page.")
            return view(*args, **kwargs)
        return checked
    return decorate


def require_login():
    view = current_app.view_functions.get(request.endpoint)
    if view is None or getattr(view, "is_public", False):  # None: a 404 or 405
        return None
    if not current_user.is_authenticated:
        return redirect(url_for("auth.login"))


def init_app(app):
    login_manager.init_app(app)
    app.before_request(require_login)
    app.teardown_appcontext(close_shop)


def take(limit, *key):
    """Count one try. False if it's over the limit."""
    return current_app.extensions["rate_limiter"].limiter.hit(limit, *key)


def give_back(limit, *key):
    current_app.extensions["rate_limiter"].storage.decr(limit.key_for(*key))


def full_url(endpoint, **values):
    """A link for emails. Uses BASE_URL because the request's host can be faked."""
    return current_app.config["BASE_URL"] + url_for(endpoint, **values)


def sign_in(user):
    session.clear()
    session.permanent = True
    session["login_at"] = time.time()
    login_user(SignedIn(user))


@bp.route("/login", methods=["GET", "POST"])
@public
def login():
    if current_user.is_authenticated:
        return redirect(url_for("pages.home"))
    if request.method == "GET":
        return render_template("login.html")

    email = request.form.get("email", "").strip().lower()
    # Counted before checking the password, so parallel tries can't slip past.
    # A successful login gives its try back.
    keys = [("login-email", email), ("login-ip", get_remote_address())]
    if not all([take(PER_MINUTE, *key) for key in keys]):
        abort(429, "Too many tries. Wait a minute, then try again.")

    user = find_user(engine(), email)
    if not password_matches(user, request.form.get("password", "")):
        if user is not None:
            db = open_shop(user.restaurant_id)
            record_audit(db, user.id, "login_failed")
            db.commit()
        flash("Wrong email or password.", "error")
        return render_template("login.html", email=email), 401

    for key in keys:
        give_back(PER_MINUTE, *key)
    db = open_shop(user.restaurant_id)
    record_audit(db, user.id, "login")
    db.commit()
    sign_in(user)
    return redirect(url_for("pages.home"))


@bp.post("/logout")
def logout():
    logout_user()
    if "demo_copy" in session:  # public demo: frees the visitor's place
        close_shop()
        current_app.extensions["demo_copies"].drop(session["demo_copy"])
    session.clear()
    return redirect(url_for("auth.login"))


@bp.route("/forgot-password", methods=["GET", "POST"])
@public
def forgot_password():
    if request.method == "GET":
        return render_template("forgot_password.html")

    # Counted for unknown emails too, so the limit doesn't show which ones exist.
    email = request.form.get("email", "").strip().lower()
    allowed = [take(PER_MINUTE, "reset-ip", get_remote_address()), take(PER_HOUR, "reset-email", email)]
    if not all(allowed):
        abort(429, "Too many reset requests. Try again later.")

    user = find_user(engine(), email)
    if user is not None and user.active and user.password_hash:
        db = open_shop(user.restaurant_id)
        token = create_token(db, user, "reset")
        record_audit(db, user.id, "reset_requested")
        db.commit()
        send_mail(
            db, current_app.config, user.email, "Reset your password",
            "Use this link within 1 hour to choose a new password:\n"
            f"{full_url('auth.reset_password', token=token)}\n\n"
            "If you didn't ask for this, ignore this email.",
        )
    flash(RESET_REPLY)
    return redirect(url_for("auth.login"))


@bp.route("/invite/<token>", methods=["GET", "POST"])
@public
def accept_invite(token):
    return choose_password(token, "invite")


@bp.route("/reset/<token>", methods=["GET", "POST"])
@public
def reset_password(token):
    return choose_password(token, "reset")


def choose_password(token, purpose):
    found = find_token(engine(), token, purpose)
    if found is None:
        abort(400, "This link has expired or was already used. Ask for a new one.")
    if request.method == "GET":
        return render_template("set_password.html", purpose=purpose)

    password = request.form.get("password", "")
    problem = password_problem(password)
    if not problem and password != request.form.get("confirm"):
        problem = "The passwords don't match."
    if problem:
        flash(problem, "error")
        return render_template("set_password.html", purpose=purpose), 400

    db = open_shop(found.restaurant_id)
    if not use_token(db, found, password):
        abort(400, "This link has expired or was already used. Ask for a new one.")
    db.commit()
    session.clear()
    flash("Password saved. You can log in now.")
    return redirect(url_for("auth.login"))
