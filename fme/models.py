"""Database tables for v2.

Every table except `settings` belongs to one restaurant. Links between tables
include restaurant_id, so the database itself refuses a row that points at
another restaurant's data.
"""
from datetime import date, datetime, time, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import (
    JSON, CheckConstraint, ForeignKey, ForeignKeyConstraint, Integer, LargeBinary, MetaData,
    String, Text, UniqueConstraint,
)
from sqlalchemy.orm import (
    DeclarativeBase, Mapped, declared_attr, mapped_column, relationship, validates,
)
from sqlalchemy.types import TypeDecorator


class Cents(TypeDecorator):
    """Money as whole cents. Refuses anything that isn't an int."""
    impl = Integer
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None and type(value) is not int:
            raise TypeError(f"Money must be whole cents (int), got {value!r}")
        return value


class ExactDecimal(TypeDecorator):
    """A Decimal stored as text, because SQLite would store it as a float."""
    impl = String(40)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if type(value) not in (Decimal, int):
            raise TypeError(f"Use Decimal, not {type(value).__name__}: {value!r}")
        return str(value)

    def process_result_value(self, value, dialect):
        return None if value is None else Decimal(value)


def utcnow():
    """Current UTC time without tzinfo, which SQLite can't store."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def one_of(column, *values):
    allowed = ", ".join(f"'{v}'" for v in values)
    return CheckConstraint(f"{column} IN ({allowed})", name=column)


JOBS = ("dough_maker", "pizza_maker", "oven", "cashier", "driver", "dishwasher")
SIZES = ("xxl", "xl", "large", "medium", "small")  # in the order pages list them
COMPLAINT_KINDS = ("late", "cold", "wrong_order", "quality", "staff")
CHANNELS = ("phone", "in_person", "delivery_app", "review")
FORECAST_METHODS = ("weekday", "linear", "boosting")
GOAL_METRICS = ("sales", "food_cost_pct", "labor_cost_pct", "waste")


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention={
        "pk": "pk_%(table_name)s",
        "fk": "fk_%(table_name)s_%(column_0_N_name)s",
        "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "ix": "ix_%(table_name)s_%(column_0_N_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
    })


class ShopOwned:
    """Mixin for tables that belong to one restaurant.

    `links` maps a column to the table it points at, always within the same
    restaurant. `rules` holds any extra constraints.
    """
    links = {}
    rules = ()

    id: Mapped[int] = mapped_column(primary_key=True)

    @declared_attr
    def restaurant_id(cls) -> Mapped[int]:
        return mapped_column(ForeignKey("restaurants.id"))

    @declared_attr.directive
    def __table_args__(cls):
        return (
            UniqueConstraint("restaurant_id", "id"),
            *(
                ForeignKeyConstraint(
                    ["restaurant_id", column],
                    [f"{table}.restaurant_id", f"{table}.id"],
                )
                for column, table in cls.links.items()
            ),
            *cls.rules,
        )


class Restaurant(Base):
    __tablename__ = "restaurants"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(60), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Setting(Base):
    """Rules shared by every restaurant, such as NY minimum wage, by start date."""
    __tablename__ = "settings"
    __table_args__ = (UniqueConstraint("key", "effective_on"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(80))
    value: Mapped[str] = mapped_column(Text)
    effective_on: Mapped[date]


class RestaurantSettings(ShopOwned, Base):
    """One restaurant's own settings, one row each."""
    __tablename__ = "restaurant_settings"
    rules = (one_of("wage_region", "upstate", "downstate"), UniqueConstraint("restaurant_id"))

    sales_tax_rate: Mapped[Decimal] = mapped_column(ExactDecimal)  # 0.0875 means 8.75%
    sales_tax_confirmed_at: Mapped[datetime | None]  # empty = placeholder, manager must confirm
    time_zone: Mapped[str] = mapped_column(String(60))
    wage_region: Mapped[str] = mapped_column(String(10))
    morning_check_time: Mapped[time] = mapped_column(default=time(9, 0))  # in time_zone
    closed_holidays_through: Mapped[date | None]  # the holidays up to here are answered; empty = never asked
    demo_now: Mapped[datetime | None]  # UTC. Only the demo shop: its clock always shows this time

    @validates("sales_tax_rate")
    def _check_rate(self, _key, rate):
        if not 0 <= rate < 1:
            raise ValueError(f"Write the tax rate as a fraction, like 0.0875 for 8.75%, not {rate}")
        return rate

    @validates("time_zone")
    def _check_time_zone(self, _key, name):
        ZoneInfo(name)  # raises if there is no such time zone
        return name


# ---------- People ----------

class User(ShopOwned, Base):
    __tablename__ = "users"
    rules = (one_of("role", "manager", "staff"),)

    email: Mapped[str] = mapped_column(String(254), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(20))
    password_hash: Mapped[str | None] = mapped_column(String(255))  # empty = invited, no password yet
    session_key: Mapped[str | None] = mapped_column(String(64))  # changing it ends the user's sessions
    active: Mapped[bool] = mapped_column(default=True)

    @validates("email")
    def _lowercase_email(self, _key, email):
        return email.strip().lower()


class AccountToken(ShopOwned, Base):
    """A one-time invite or password reset link. Only the token's hash is stored."""
    __tablename__ = "account_tokens"
    links = {"user_id": "users"}
    rules = (one_of("purpose", "invite", "reset"),)

    user_id: Mapped[int]
    purpose: Mapped[str] = mapped_column(String(10))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]  # also set when the link is cancelled
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Outbox(ShopOwned, Base):
    """Emails saved instead of sent, for development. They contain working links."""
    __tablename__ = "outbox"

    to_email: Mapped[str] = mapped_column(String(254))
    subject: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class StaffProfile(ShopOwned, Base):
    __tablename__ = "staff_profiles"
    links = {"user_id": "users"}
    rules = (one_of("job", *JOBS), UniqueConstraint("user_id"))

    user_id: Mapped[int]
    job: Mapped[str] = mapped_column(String(20))
    hourly_wage_cents: Mapped[int | None] = mapped_column(Cents)  # empty = salaried
    hired_on: Mapped[date]
    minor: Mapped[bool] = mapped_column(default=False)  # 16 or 17 years old
    also_jobs: Mapped[list] = mapped_column(JSON, default=list)  # other jobs they can work

    user: Mapped[User] = relationship(viewonly=True)

    @property
    def jobs(self):
        return [self.job, *self.also_jobs]


class Availability(ShopOwned, Base):
    """When someone can work on one weekday. No rows at all means they haven't said."""
    __tablename__ = "availability"
    links = {"staff_profile_id": "staff_profiles"}
    rules = (UniqueConstraint("staff_profile_id", "weekday"),
             CheckConstraint("weekday BETWEEN 0 AND 6", name="weekday"))

    staff_profile_id: Mapped[int]
    weekday: Mapped[int]  # 0 = Monday
    starts: Mapped[time | None]  # empty = can't work that day
    ends: Mapped[time | None]  # at or before `starts` = the next day, so 00:00 to 00:00 is all day


class Document(ShopOwned, Base):
    """A file the manager shared with one person. Kept here because static/ is public."""
    __tablename__ = "documents"
    links = {"staff_profile_id": "staff_profiles"}

    staff_profile_id: Mapped[int]
    name: Mapped[str] = mapped_column(String(120))
    content_type: Mapped[str] = mapped_column(String(40))
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)  # not loaded in lists
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


# ---------- Ingredients, recipes and menu ----------

class Ingredient(ShopOwned, Base):
    __tablename__ = "ingredients"
    rules = (one_of("unit", "lb", "oz", "each"), UniqueConstraint("restaurant_id", "name"))

    name: Mapped[str] = mapped_column(String(120))
    unit: Mapped[str] = mapped_column(String(10))
    pack_label: Mapped[str] = mapped_column(String(80))
    pack_size: Mapped[Decimal] = mapped_column(ExactDecimal)  # in `unit`
    pack_price_cents: Mapped[int] = mapped_column(Cents)

    @property
    def unit_cost(self):
        """Dollars per unit, for display. Costing works from the pack price."""
        return Decimal(self.pack_price_cents) / 100 / self.pack_size


class PriceHistory(ShopOwned, Base):
    __tablename__ = "price_history"
    links = {"ingredient_id": "ingredients"}

    ingredient_id: Mapped[int]
    pack_size: Mapped[Decimal] = mapped_column(ExactDecimal)
    pack_price_cents: Mapped[int] = mapped_column(Cents)
    effective_on: Mapped[date]


class Recipe(ShopOwned, Base):
    __tablename__ = "recipes"
    rules = (one_of("size", *SIZES), UniqueConstraint("restaurant_id", "name"))

    name: Mapped[str] = mapped_column(String(120))
    size: Mapped[str] = mapped_column(String(10))
    dough_ball_oz: Mapped[Decimal] = mapped_column(ExactDecimal)

    lines: Mapped[list["RecipeLine"]] = relationship(viewonly=True, order_by="RecipeLine.id")


class RecipeLine(ShopOwned, Base):
    """One ingredient in a pie, including the box."""
    __tablename__ = "recipe_lines"
    links = {"recipe_id": "recipes", "ingredient_id": "ingredients"}
    rules = (one_of("unit", "lb", "oz", "each"), UniqueConstraint("recipe_id", "ingredient_id"))

    recipe_id: Mapped[int]
    ingredient_id: Mapped[int]
    portion: Mapped[Decimal] = mapped_column(ExactDecimal)
    unit: Mapped[str] = mapped_column(String(10))

    ingredient: Mapped[Ingredient] = relationship(viewonly=True)


class MenuItem(ShopOwned, Base):
    __tablename__ = "menu_items"
    links = {"recipe_id": "recipes"}
    rules = (UniqueConstraint("restaurant_id", "name"),)

    recipe_id: Mapped[int]
    name: Mapped[str] = mapped_column(String(120))
    price_cents: Mapped[int] = mapped_column(Cents)
    active: Mapped[bool] = mapped_column(default=True)

    recipe: Mapped[Recipe] = relationship(viewonly=True)


# ---------- Daily operations ----------

class DailySale(ShopOwned, Base):
    __tablename__ = "daily_sales"
    links = {"menu_item_id": "menu_items"}
    rules = (UniqueConstraint("menu_item_id", "sold_on"),)

    menu_item_id: Mapped[int]
    sold_on: Mapped[date]
    quantity: Mapped[int]


class SalesUpload(ShopOwned, Base):
    """A sales history file. `content` is dropped once it's saved; `matching` is reused for the next file."""
    __tablename__ = "sales_uploads"
    links = {"user_id": "users"}

    user_id: Mapped[int]
    content: Mapped[str | None] = mapped_column(Text)
    matching: Mapped[list] = mapped_column(JSON)  # [{"item": "cheese", "size": "l", "menu_item_id": 1}], None = skip
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    saved_at: Mapped[datetime | None]


class InventoryCount(ShopOwned, Base):
    __tablename__ = "inventory_counts"
    links = {"ingredient_id": "ingredients"}

    ingredient_id: Mapped[int]
    counted_on: Mapped[date]
    quantity: Mapped[Decimal] = mapped_column(ExactDecimal)  # in the ingredient's unit


class DoughBatch(ShopOwned, Base):
    __tablename__ = "dough_batches"
    rules = (one_of("size", *SIZES),)

    made_on: Mapped[date]
    size: Mapped[str] = mapped_column(String(10))
    balls: Mapped[int]  # made
    balls_left: Mapped[int]  # not used or tossed yet
    balls_tossed: Mapped[int] = mapped_column(default=0)
    tossed_on: Mapped[date | None]


class Event(ShopOwned, Base):
    __tablename__ = "events"
    rules = (one_of("kind", "holiday", "game", "custom"),)

    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(20))
    event_date: Mapped[date]


class ClosedDay(ShopOwned, Base):
    """A day the shop doesn't open: no forecast, no dough, and not a day with zero sales."""
    __tablename__ = "closed_days"
    rules = (UniqueConstraint("restaurant_id", "day"),)

    day: Mapped[date]
    reason: Mapped[str] = mapped_column(String(120))


class Deal(ShopOwned, Base):
    __tablename__ = "deals"
    rules = (one_of("status", "draft", "live", "ended"),)

    title: Mapped[str] = mapped_column(String(120))
    items: Mapped[list] = mapped_column(JSON)  # [{"menu_item_id": 1, "quantity": 2}]
    price_cents: Mapped[int] = mapped_column(Cents)
    starts_on: Mapped[date]
    ends_on: Mapped[date]
    weekdays: Mapped[list] = mapped_column(JSON)  # 0 = Monday
    status: Mapped[str] = mapped_column(String(10), default="draft")


class DealSale(ShopOwned, Base):
    """How many times a deal was sold in a day. Its pies are also in daily_sales."""
    __tablename__ = "deal_sales"
    links = {"deal_id": "deals"}
    rules = (UniqueConstraint("deal_id", "sold_on"),)

    deal_id: Mapped[int]
    sold_on: Mapped[date]
    quantity: Mapped[int]


class ForecastBacktest(ShopOwned, Base):
    """One way to forecast, tested by the nightly retrain: how far off it was, in pies a day."""
    __tablename__ = "forecast_backtests"
    rules = (one_of("method", *FORECAST_METHODS), UniqueConstraint("restaurant_id", "trained_on", "method", "top_down"))

    trained_on: Mapped[date]
    method: Mapped[str] = mapped_column(String(10))
    top_down: Mapped[bool]  # pies that sell few get a share of the shop's total
    used: Mapped[bool]      # the shop's choice that night
    periods: Mapped[int]    # 28-day tests; 0 = still learning
    item_mae: Mapped[Decimal | None] = mapped_column(ExactDecimal)
    size_mae: Mapped[Decimal | None] = mapped_column(ExactDecimal)  # decides which one is used
    shop_mae: Mapped[Decimal | None] = mapped_column(ExactDecimal)
    # Only on the used row: the misses of what the shop would really have used in each period, see pick_scores().
    pick_item_mae: Mapped[Decimal | None] = mapped_column(ExactDecimal)
    pick_size_mae: Mapped[Decimal | None] = mapped_column(ExactDecimal)
    pick_shop_mae: Mapped[Decimal | None] = mapped_column(ExactDecimal)


class ForecastRun(ShopOwned, Base):
    """Before migration 0010, each pie chose its own model. Kept as a record; nothing writes or reads it now."""
    __tablename__ = "forecast_runs"
    links = {"menu_item_id": "menu_items"}
    rules = (one_of("method", *FORECAST_METHODS), UniqueConstraint("menu_item_id", "trained_on"))

    menu_item_id: Mapped[int]
    trained_on: Mapped[date]
    days: Mapped[int]  # days of sales it learned from
    method: Mapped[str] = mapped_column(String(10))
    linear_mae: Mapped[Decimal | None] = mapped_column(ExactDecimal)  # empty while still learning
    boosting_mae: Mapped[Decimal | None] = mapped_column(ExactDecimal)


class MorningBrief(ShopOwned, Base):
    __tablename__ = "morning_briefs"
    rules = (UniqueConstraint("restaurant_id", "brief_date"),)

    brief_date: Mapped[date]
    lines: Mapped[list] = mapped_column(JSON)  # as made by checks() in fme/morning.py
    created_at: Mapped[datetime]  # UTC


# ---------- Buying ----------

class Supplier(ShopOwned, Base):
    __tablename__ = "suppliers"

    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str | None] = mapped_column(String(254))
    phone: Mapped[str | None] = mapped_column(String(40))


class Order(ShopOwned, Base):
    __tablename__ = "orders"
    links = {"supplier_id": "suppliers"}
    rules = (one_of("status", "draft", "approved", "sent", "received"),)

    supplier_id: Mapped[int]
    status: Mapped[str] = mapped_column(String(10), default="draft")
    needed_on: Mapped[date | None]
    received_on: Mapped[date | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    supplier: Mapped[Supplier] = relationship(viewonly=True)
    lines: Mapped[list["OrderLine"]] = relationship(viewonly=True, order_by="OrderLine.id")


class OrderLine(ShopOwned, Base):
    __tablename__ = "order_lines"
    links = {"order_id": "orders", "ingredient_id": "ingredients"}

    order_id: Mapped[int]
    ingredient_id: Mapped[int]
    packs: Mapped[int]
    packs_received: Mapped[int | None]  # empty until the order is received
    # Copied from the ingredient, which may change later.
    pack_size: Mapped[Decimal] = mapped_column(ExactDecimal)
    pack_price_cents: Mapped[int] = mapped_column(Cents)

    ingredient: Mapped[Ingredient] = relationship(viewonly=True)


class Bill(ShopOwned, Base):
    __tablename__ = "bills"
    links = {"supplier_id": "suppliers", "order_id": "orders"}

    supplier_id: Mapped[int]
    order_id: Mapped[int | None]
    number: Mapped[str | None] = mapped_column(String(60))
    total_cents: Mapped[int] = mapped_column(Cents)
    billed_on: Mapped[date]
    due_on: Mapped[date | None]
    paid_on: Mapped[date | None]

    supplier: Mapped[Supplier] = relationship(viewonly=True)
    lines: Mapped[list["BillLine"]] = relationship(viewonly=True, order_by="BillLine.id")


class BillLine(ShopOwned, Base):
    __tablename__ = "bill_lines"
    links = {"bill_id": "bills", "ingredient_id": "ingredients"}

    bill_id: Mapped[int]
    ingredient_id: Mapped[int]
    packs: Mapped[int]
    pack_size: Mapped[Decimal] = mapped_column(ExactDecimal)
    pack_price_cents: Mapped[int] = mapped_column(Cents)

    ingredient: Mapped[Ingredient] = relationship(viewonly=True)


# ---------- Complaints and goals ----------

class Complaint(ShopOwned, Base):
    __tablename__ = "complaints"
    links = {"user_id": "users"}
    rules = (one_of("kind", *COMPLAINT_KINDS), one_of("channel", *CHANNELS))

    user_id: Mapped[int]  # who logged it
    kind: Mapped[str] = mapped_column(String(20))
    channel: Mapped[str] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(Text)
    happened_at: Mapped[datetime]  # UTC


class Goal(ShopOwned, Base):
    """The manager's target for one number, checked per day or per week."""
    __tablename__ = "goals"
    rules = (
        one_of("metric", *GOAL_METRICS), one_of("period", "day", "week"),
        UniqueConstraint("restaurant_id", "metric"),
    )

    metric: Mapped[str] = mapped_column(String(20))
    period: Mapped[str] = mapped_column(String(10))
    target: Mapped[Decimal] = mapped_column(ExactDecimal)  # dollars, or a percentage like 26


# ---------- Scheduling ----------

class Schedule(ShopOwned, Base):
    __tablename__ = "schedules"
    rules = (one_of("status", "draft", "published"), UniqueConstraint("restaurant_id", "week_start"))

    week_start: Mapped[date]
    status: Mapped[str] = mapped_column(String(10), default="draft")
    school_out: Mapped[bool] = mapped_column(default=False)  # no school all week: other limits for minors
    published_at: Mapped[datetime | None]


class Shift(ShopOwned, Base):
    __tablename__ = "shifts"
    links = {"schedule_id": "schedules", "staff_profile_id": "staff_profiles", "called_out_id": "staff_profiles"}
    rules = (one_of("job", *JOBS),)

    schedule_id: Mapped[int]
    staff_profile_id: Mapped[int | None]  # empty = open, or needs cover if called_out_id is set
    called_out_id: Mapped[int | None]  # who called in sick
    job: Mapped[str] = mapped_column(String(20))
    starts_at: Mapped[datetime]  # UTC, like ends_at and sent_home_at
    ends_at: Mapped[datetime]
    break_minutes: Mapped[int] = mapped_column(default=0)  # unpaid
    sent_home_at: Mapped[datetime | None]  # when they left, if sent home early

    schedule: Mapped[Schedule] = relationship(viewonly=True)


class StaffingRule(ShopOwned, Base):
    """How many people one job needs in a day."""
    __tablename__ = "staffing_rules"
    rules = (one_of("job", *JOBS), UniqueConstraint("restaurant_id", "job"))

    job: Mapped[str] = mapped_column(String(20))
    minimum: Mapped[int]
    pies_per_person: Mapped[int | None]  # empty = the minimum is enough on any day


class Request(ShopOwned, Base):
    __tablename__ = "requests"
    links = {"staff_profile_id": "staff_profiles", "shift_id": "shifts", "coworker_id": "staff_profiles",
             "decided_by_id": "users"}
    rules = (
        one_of("kind", "sick", "time_off", "swap", "pay_advance", "pickup"),
        one_of("status", "pending", "approved", "denied"),
    )

    staff_profile_id: Mapped[int]
    shift_id: Mapped[int | None]
    kind: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(10), default="pending")
    details: Mapped[str | None] = mapped_column(Text)
    starts_on: Mapped[date | None]  # time off, or the day of a sick call
    ends_on: Mapped[date | None]
    amount_cents: Mapped[int | None] = mapped_column(Cents)  # pay advance
    sick_minutes: Mapped[int | None]  # sick leave used by a sick call
    coworker_id: Mapped[int | None]  # who a swap gives the shift to
    agreed_at: Mapped[datetime | None]  # when the coworker said yes
    decided_by_id: Mapped[int | None]
    decided_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    shift: Mapped[Shift | None] = relationship(viewonly=True)


class Notification(ShopOwned, Base):
    __tablename__ = "notifications"
    links = {"user_id": "users"}

    user_id: Mapped[int]
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    read_at: Mapped[datetime | None]


class AuditLog(ShopOwned, Base):
    __tablename__ = "audit_log"
    links = {"user_id": "users"}

    user_id: Mapped[int | None]
    action: Mapped[str] = mapped_column(String(80))
    details: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
