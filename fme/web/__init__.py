"""The v2 web app.

    flask --app fme.web run -p 5001

Settings come from .env (see .env.example) or environment variables. Every page
needs a login unless its view is marked @public. PUBLIC_DEMO=true runs the public
demo instead of a real shop (see demo.py).
"""
import os
from datetime import timedelta
from pathlib import Path

from dotenv import dotenv_values
from flask import Flask, g, render_template, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_login import current_user
from flask_wtf.csrf import CSRFProtect
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from fme.db import make_engine
from fme.mail import BACKENDS
from fme.sales_import import MAX_FILE_MB as MAX_SALES_MB
from fme.shop import demo_day
from fme.web.nav import nav_for

ROOT = Path(__file__).resolve().parent.parent.parent
ENV_FILE = ROOT / ".env"
SESSION_HOURS = 8


def hide_demo_banner():
    """For demo/record.py, which adds its own "Demo data" caption. Read from the environment only, never from .env."""
    return os.environ.get("HIDE_DEMO_BANNER", "").lower() == "true"


def load_config():
    env = {**dotenv_values(ENV_FILE), **os.environ}

    def required(name, hint):
        if not env.get(name):
            raise RuntimeError(f"{name} is not set. {hint} See .env.example.")
        return env[name]

    public_demo = env.get("PUBLIC_DEMO", "").lower() == "true"
    if public_demo:
        env["MAIL_BACKEND"] = "off"
        env["BASE_URL"] = env.get("RENDER_EXTERNAL_URL") or env.get("BASE_URL")

    config = {
        "SECRET_KEY": required("SECRET_KEY", "The app needs it to sign login cookies."),
        "BASE_URL": required("BASE_URL", "Links in emails start with it.").rstrip("/"),
        "MAIL_BACKEND": required("MAIL_BACKEND", "Use outbox for development or smtp."),
        "SMTP_HOST": env.get("SMTP_HOST"),
        "SMTP_PORT": int(env.get("SMTP_PORT") or 587),
        "SMTP_USER": env.get("SMTP_USER"),
        "SMTP_PASSWORD": env.get("SMTP_PASSWORD"),
        "SMTP_FROM": env.get("SMTP_FROM"),
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SECURE": (env.get("COOKIE_SECURE") or "true").lower() not in ("false", "0", "no"),
        "SESSION_COOKIE_SAMESITE": "Lax",
        "PERMANENT_SESSION_LIFETIME": timedelta(hours=SESSION_HOURS),
        "SESSION_REFRESH_EACH_REQUEST": False,
        "WTF_CSRF_TIME_LIMIT": None,  # valid as long as the session
        "MAX_CONTENT_LENGTH": 64 * 1024,
        "HIDE_DEMO_BANNER": hide_demo_banner(),
        "PUBLIC_DEMO": public_demo,
        "PUBLIC_DEMO_DIR": env.get("PUBLIC_DEMO_DIR") or ROOT / "public-demo",
        "MAX_SALES_KB": MAX_SALES_MB * 1024,
        # Proxies between visitors and the app. Too high lets people fake their address; 0 means none.
        "TRUSTED_PROXIES": int(env.get("TRUSTED_PROXIES") or 0),
    }
    if len(config["SECRET_KEY"]) < 32:
        raise RuntimeError("SECRET_KEY is too short. Use at least 32 random characters.")
    if config["MAIL_BACKEND"] not in BACKENDS and not public_demo:
        raise RuntimeError(f"MAIL_BACKEND must be one of: {', '.join(BACKENDS)}")
    if config["MAIL_BACKEND"] == "smtp":
        required("SMTP_HOST", "MAIL_BACKEND=smtp needs it.")
        required("SMTP_FROM", "MAIL_BACKEND=smtp needs it.")
    return config


def create_app():
    from fme.web import (  # noqa: F401 (some only add routes)
        auth, buying, deals, demo, events, feedback, forecast, forms, kitchen, pages, portal, public, team,
    )

    app = Flask(__name__, static_folder=ROOT / "static", static_url_path="/static")
    auth.public(app.view_functions["static"])
    app.config.update(load_config())
    if app.config["HIDE_DEMO_BANNER"]:
        app.logger.warning("HIDE_DEMO_BANNER is on, so pages don't say they show demo data. "
                           "It is for recording the demo video only. Turn it off for anything else.")
    if app.config["TRUSTED_PROXIES"]:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=app.config["TRUSTED_PROXIES"], x_proto=1, x_host=0)
    # Counts are kept in memory, so limits only hold with one server process.
    app.extensions["rate_limiter"] = Limiter(get_remote_address, app=app, storage_uri="memory://")
    if app.config["PUBLIC_DEMO"]:
        app.config["MAX_SALES_KB"] = demo.MAX_UPLOAD_KB
        demo.init_app(app)  # first, so its checks run before every other
    else:
        app.extensions["engine"] = make_engine()
    app.before_request(team.allow_uploads)  # before CSRFProtect, which reads the form
    CSRFProtect(app).exempt(demo.start)
    auth.init_app(app)
    app.register_blueprint(auth.bp)
    app.register_blueprint(pages.bp)
    app.register_blueprint(public.bp)
    app.jinja_env.filters.update(forms.FILTERS)

    @app.context_processor
    def add_navigation():
        if not current_user.is_authenticated:
            return {"demo_day": app.config.get("DEMO_DAY")}
        return {**nav_for(current_user.role), "waiting": team.badges(),
                "demo_day": None if app.config["HIDE_DEMO_BANNER"] else demo_day(g.db)}

    @app.errorhandler(HTTPException)
    def show_error(error):
        if "db" in g:
            g.db.rollback()  # the page still looks up its badges
        return render_template("error.html", error=error), error.code

    @app.after_request
    def add_headers(response):
        # No private pages via the Back button. Static files keep Flask's default: browsers
        # store them, but check for a newer copy each time.
        if request.endpoint != "static" or response.status_code >= 400:
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"  # reset links stay out of other sites' logs
        if request.is_secure:  # from now on, browsers only use https for this address
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    return app
