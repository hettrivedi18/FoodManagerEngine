import re
import time
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, select

from fme.db import admin_session, make_engine, shop_session
from fme.models import (
    Availability, Base, Bill, BillLine, ClosedDay, Complaint, DailySale, Deal, DealSale, DoughBatch, Event,
    ForecastBacktest, Goal, Ingredient, InventoryCount, MenuItem, MorningBrief, Notification, Order, OrderLine,
    Request, Restaurant, Schedule, Shift, StaffingRule, StaffProfile, User, utcnow,
)
from fme.schedule import ensure_week, monday_of, save_shift
from fme.security import find_user, set_password
from fme.seed import seed
from fme.web import create_app

END_DATE = date(2026, 12, 22)


@pytest.fixture(autouse=True)
def temporary_database(tmp_path, monkeypatch):
    """Point everything at a throwaway file, so tests never touch real data."""
    monkeypatch.setenv("PIZZO_DB_URL", f"sqlite:///{tmp_path / 'test.db'}")


@pytest.fixture
def engine():
    engine = make_engine()
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def pizzo(engine):
    """Id of a freshly seeded Pizzo."""
    return seed(engine, END_DATE)


# ---------- Web app ----------

PASSWORD = "correct horse battery"
MANAGER, STAFF = "maria@pizzo.example", "sam@pizzo.example"


@pytest.fixture(autouse=True)
def web_settings(tmp_path, monkeypatch):
    """Fixed settings, ignoring the developer's own .env."""
    monkeypatch.setattr("fme.web.ENV_FILE", tmp_path / "no.env")
    for name in ("COOKIE_SECURE", "SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SECRET_KEY", "test-only-" * 4)
    monkeypatch.setenv("BASE_URL", "https://shop.example")
    monkeypatch.setenv("MAIL_BACKEND", "outbox")


@pytest.fixture
def app(engine, pizzo):
    """The web app on a seeded Pizzo, where Maria and Sam have PASSWORD."""
    with shop_session(engine, pizzo) as session:
        for email in (MANAGER, STAFF):
            set_password(session, session.scalar(select(User).where(User.email == email)), PASSWORD)
        session.commit()
    app = create_app()
    app.config["WTF_CSRF_ENABLED"] = False  # test_csrf.py turns it back on
    yield app
    app.extensions["engine"].dispose()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def log_in(app):
    """log_in(email) returns a new logged-in browser."""
    def log_in(email, password=PASSWORD):
        client = app.test_client()
        assert try_login(client, email, password).status_code == 302
        return client
    return log_in


@pytest.fixture
def clock(monkeypatch):
    """clock(seconds) moves time forward for cookies, limits and links."""
    real, moved = time.time, [0]
    monkeypatch.setattr(time, "time", lambda: real() + moved[0])
    monkeypatch.setattr("fme.security.utcnow", lambda: utcnow() + timedelta(seconds=moved[0]))

    def forward(seconds):
        moved[0] += seconds
    return forward


@pytest.fixture
def other_shop(engine, pizzo):
    """A second restaurant with a manager and one staff member. Returns their ids."""
    with admin_session(engine) as session:
        shop = Restaurant(slug="other", name="Other")
        session.add(shop)
        session.flush()
        people = [User(restaurant_id=shop.id, email=f"{role}@other.example", name=role, role=role)
                  for role in ("manager", "staff")]
        session.add_all(people)
        session.commit()
        return shop.id, *(person.id for person in people)


def try_login(client, email, password=PASSWORD):
    return client.post("/login", data={"email": email, "password": password})


def user(engine, email):
    return find_user(engine, email)


def link_in(text, purpose):
    """The path of the link in an email or page."""
    return re.search(rf"https://shop\.example(/{purpose}/[\w-]+)", text).group(1)


# ---------- Pizza core ----------

TODAY = END_DATE + timedelta(days=1)  # Wednesday, Dec 23; dough made tonight is for Friday


@pytest.fixture
def nine_am(monkeypatch):
    """It is 9:00 AM on TODAY in Buffalo."""
    monkeypatch.setattr("fme.shop.utcnow", lambda: datetime(2026, 12, 23, 14, 0))


@pytest.fixture
def quiet(engine, pizzo):
    """A session on Pizzo with its recipes and prices, but no sales, stock, orders, events or shifts yet."""
    with shop_session(engine, pizzo) as session:
        for model in (Request, Shift, Schedule, Availability, Notification, BillLine, Bill, OrderLine, Order, DailySale, InventoryCount, DoughBatch, Complaint, Goal,
                      Event, DealSale, Deal, ClosedDay, ForecastBacktest, MorningBrief, StaffingRule):
            session.execute(delete(model))
        session.commit()
        yield session


def named(session, model, name):
    return session.scalar(select(model).where(model.name == name))


def add_sales(session, day, **pies):
    """add_sales(session, day, large_cheese=84)"""
    session.add_all(
        DailySale(menu_item_id=named(session, MenuItem, name.replace("_", " ").capitalize()).id,
                  sold_on=day, quantity=quantity) for name, quantity in pies.items())
    session.flush()


def two_sizes(balls):
    """{size: count} for the sizes Pizzo makes. The others must be 0."""
    assert not any(count for size, count in balls.items() if size not in ("large", "medium"))
    return {size: balls[size] for size in ("large", "medium")}


def add_count(session, day, name, quantity):
    session.add(InventoryCount(ingredient_id=named(session, Ingredient, name).id, counted_on=day,
                               quantity=Decimal(str(quantity))))
    session.flush()


# ---------- Staff ----------

NEXT_MONDAY = date(2026, 12, 28)


def staff(session, first_name):
    """Someone's profile, like staff(session, "Dee")."""
    return session.scalar(select(StaffProfile).join(User, User.id == StaffProfile.user_id)
                          .where(User.name.like(f"{first_name} %")))


def add_shift(session, name, day, starts, ends, rest=0, job=None, publish=True):
    """add_shift(session, "Dee", day, "14:00", "22:00", rest=45). No name means an open shift."""
    profile = staff(session, name) if name else None
    shift = save_shift(session, None, profile, job or (profile.job if profile else "oven"), day,
                       clock_time(starts), clock_time(ends), rest, None, datetime(2026, 12, 23, 14, 0))
    if publish:
        ensure_week(session, monday_of(day)).status = "published"
    session.flush()
    return shift


def clock_time(text):
    return datetime.strptime(text, "%H:%M").time()


def messages(session, first_name):
    return session.scalars(select(Notification.message).where(
        Notification.user_id == staff(session, first_name).user_id).order_by(Notification.id)).all()
