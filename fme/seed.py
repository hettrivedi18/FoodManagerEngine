"""Create Pizzo, the demo pizza shop. All people and sales are made up.

    python -m fme.seed                         # 120 days of sales ending yesterday
    python -m fme.seed --reset                 # replace Pizzo's data
    python -m fme.seed --end-date 2026-12-22   # repeatable: same date, same data
"""
import argparse
import random
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import delete, select

from fme.db import admin_session, make_engine, shop_session
from fme.models import (
    Base, DailySale, Deal, Event, Ingredient, MenuItem, PriceHistory, Recipe,
    RecipeLine, Restaurant, RestaurantSettings, ShopOwned, StaffProfile, User,
)

SLUG = "pizzo"
SEED = 42
HISTORY_DAYS = 120
# The last 120 days may not include a Super Bowl, so the two weeks around the
# most recent one are always added.
SUPER_BOWL_BLOCK = (date(2026, 2, 2), date(2026, 2, 15))

# A dough ball is 60% flour by weight; the rest is mostly water.
FLOUR_SHARE = Decimal("0.60")

# Placeholder: Erie County, NY rate. Left unconfirmed so the manager must check it.
PLACEHOLDER_TAX_RATE = Decimal("0.0875")

STAFF = [  # name, job, hourly wage in cents
    ("Sam Rivera", "dough_maker", 1900),
    ("Jo Kowalski", "pizza_maker", 1850),
    ("Dee Carter", "oven", 1800),
    ("Priya Nair", "cashier", 1650),
    ("Marcus Lee", "driver", 1650),
    ("Ana Lopez", "dishwasher", 1600),
]

INGREDIENTS = [  # name, unit, pack label, pack size, pack price in cents
    ("High-gluten flour", "lb", "50 lb bag", "50", 2400),
    ("Pizza sauce", "oz", "#10 can (105 oz)", "105", 700),
    ("Mozzarella", "lb", "4 x 5 lb bags", "20", 5200),
    ("Pepperoni", "lb", "25 lb case", "25", 9500),
    ("Chicken wings", "lb", "40 lb case", "40", 11200),
    ("Yeast, oil, salt", "each", "per dough ball", "1", 5),
    ("Large box", "each", "50 bundle", "50", 2750),
    ("Medium box", "each", "50 bundle", "50", 2000),
]

PIES = [  # name, size, dough oz, sauce oz, mozzarella oz, pepperoni oz, menu price in cents, usual sales
    ("Large cheese", "large", 22, 6, 12, 0, 1799, 34),
    ("Large pepperoni", "large", 22, 6, 12, 3, 1999, 42),
    ("Medium cheese", "medium", 13, 4, 7, 0, 1399, 15),
    ("Medium pepperoni", "medium", 13, 4, 7, 2, 1549, 18),
]

WEEKDAY_FACTOR = [0.75, 0.80, 0.85, 0.95, 1.50, 1.45, 1.05]  # Monday first

# (date, name, kind, large pie factor, medium pie factor)
# Bills home dates: https://www.buffalobills.com/news/buffalo-bills-schedule-2026
# The final home game (Jets) had no date when this was written.
EVENTS = [
    (date(2026, 2, 8), "Super Bowl LX", "game", 2.2, 1.6),
    (date(2026, 2, 14), "Valentine's Day", "holiday", 1.0, 1.25),
    (date(2026, 9, 7), "Labor Day", "holiday", 0.8, 0.8),
    (date(2026, 9, 17), "Bills home game vs. Lions", "game", 1.4, 1.15),
    (date(2026, 9, 27), "Bills home game vs. Chargers", "game", 1.4, 1.15),
    (date(2026, 10, 4), "Bills home game vs. Patriots", "game", 1.4, 1.15),
    (date(2026, 10, 31), "Halloween", "holiday", 1.35, 1.25),
    (date(2026, 11, 1), "Bills home game vs. Ravens", "game", 1.4, 1.15),
    (date(2026, 11, 22), "Bills home game vs. Dolphins", "game", 1.4, 1.15),
    (date(2026, 11, 25), "Thanksgiving Eve", "holiday", 1.5, 1.3),
    (date(2026, 11, 26), "Thanksgiving", "holiday", 0.4, 0.4),
    (date(2026, 11, 26), "Bills home game vs. Chiefs", "game", 1.4, 1.15),
    (date(2026, 12, 19), "Bills home game vs. Bears", "game", 1.4, 1.15),
    (date(2026, 12, 24), "Christmas Eve", "holiday", 0.7, 0.7),
    (date(2026, 12, 25), "Christmas Day", "holiday", 0.3, 0.3),
    (date(2026, 12, 31), "New Year's Eve", "holiday", 1.5, 1.3),
    (date(2027, 1, 1), "New Year's Day", "holiday", 1.1, 1.1),
    (date(2027, 2, 14), "Super Bowl LXI", "game", 2.2, 1.6),
]

DEALS = [  # title, pie, quantity, price in cents, weekday, first and last day before the end date, sales factor
    ("Medium Monday: 2 medium cheese for $22", "Medium cheese", 2, 2200, 0, 90, 63, 1.8),
    ("Tuesday large cheese for $14.99", "Large cheese", 1, 1499, 1, 48, 21, 1.5),
]


def sales_dates(end_date):
    days = {end_date - timedelta(days=n) for n in range(HISTORY_DAYS)}
    first, last = SUPER_BOWL_BLOCK
    while first <= min(last, end_date):
        days.add(first)
        first += timedelta(days=1)
    return sorted(days)


def pies_sold(day, pie, size, usual, end_date):
    factor = WEEKDAY_FACTOR[day.weekday()]
    for event_date, _, _, large, medium in EVENTS:
        if event_date == day:
            factor *= large if size == "large" else medium
    for _, deal_pie, _, _, weekday, first, last, boost in DEALS:
        if pie == deal_pie and day.weekday() == weekday and last <= (end_date - day).days <= first:
            factor *= boost
    # Seeded per day and pie, so a day's noise never depends on the other days.
    noise = random.Random(f"{SEED}:{day}:{pie}").gauss(1, 0.07)
    return max(0, round(usual * factor * noise))


def _clear(session):
    models = {m.local_table: m.class_ for m in Base.registry.mappers}
    for table in reversed(Base.metadata.sorted_tables):
        if issubclass(models[table], ShopOwned):
            session.execute(delete(models[table]))
    session.expire_all()


def _fill(session, end_date):
    days = sales_dates(end_date)

    def save(*rows):
        session.add_all(rows)
        session.flush()  # assigns ids for the rows that follow

    save(RestaurantSettings(
        sales_tax_rate=PLACEHOLDER_TAX_RATE, time_zone="America/New_York", wage_region="upstate",
    ))
    save(User(email="maria@pizzo.example", name="Maria Russo", role="manager"))
    for name, job, wage in STAFF:
        user = User(email=f"{name.split()[0].lower()}@pizzo.example", name=name, role="staff")
        save(user)
        save(StaffProfile(user_id=user.id, job=job, hourly_wage_cents=wage, hired_on=days[0]))

    stock = {}
    for name, unit, label, size, price in INGREDIENTS:
        stock[name] = Ingredient(
            name=name, unit=unit, pack_label=label, pack_size=Decimal(size), pack_price_cents=price
        )
        save(stock[name])
        save(PriceHistory(
            ingredient_id=stock[name].id, pack_size=Decimal(size), pack_price_cents=price,
            effective_on=days[0],
        ))

    menu = {}
    for name, size, dough, sauce, cheese, pepperoni, price, usual in PIES:
        recipe = Recipe(name=name, size=size, dough_ball_oz=Decimal(dough))
        save(recipe)
        portions = [
            ("High-gluten flour", dough * FLOUR_SHARE, "oz"),
            ("Pizza sauce", Decimal(sauce), "oz"),
            ("Mozzarella", Decimal(cheese), "oz"),
            ("Pepperoni", Decimal(pepperoni), "oz"),
            ("Yeast, oil, salt", Decimal(1), "each"),
            (f"{size.capitalize()} box", Decimal(1), "each"),
        ]
        save(*(
            RecipeLine(recipe_id=recipe.id, ingredient_id=stock[item].id, portion=portion, unit=unit)
            for item, portion, unit in portions if portion
        ))
        menu[name] = MenuItem(recipe_id=recipe.id, name=name, price_cents=price)
        save(menu[name])
        save(*(
            DailySale(menu_item_id=menu[name].id, sold_on=day,
                      quantity=pies_sold(day, name, size, usual, end_date))
            for day in days
        ))

    save(*(Event(name=name, kind=kind, event_date=day) for day, name, kind, _, _ in EVENTS))
    save(*(
        Deal(
            title=title, items=[{"menu_item_id": menu[pie].id, "quantity": quantity}],
            price_cents=price, weekdays=[weekday], status="ended",
            starts_on=end_date - timedelta(days=first), ends_on=end_date - timedelta(days=last),
        )
        for title, pie, quantity, price, weekday, first, last, _ in DEALS
    ))


def seed(engine, end_date=None, reset=False):
    """Create Pizzo and return its id. All or nothing: an error changes nothing."""
    end_date = end_date or date.today() - timedelta(days=1)
    with engine.begin() as connection:
        with admin_session(connection) as admin:
            shop = admin.scalar(select(Restaurant).where(Restaurant.slug == SLUG))
            if shop and not reset:
                raise SystemExit("Pizzo already exists. Use --reset to replace all of its data.")
            if not shop:
                shop = Restaurant(slug=SLUG, name="Pizzo")
                admin.add(shop)
                admin.flush()
            shop_id = shop.id
            with shop_session(connection, shop_id) as session:
                _clear(session)
                _fill(session, end_date)
                session.commit()
            admin.commit()
    return shop_id


def main():
    parser = argparse.ArgumentParser(description="Create the Pizzo demo shop.")
    parser.add_argument("--end-date", type=date.fromisoformat, help="last day of sales (default: yesterday)")
    parser.add_argument("--reset", action="store_true", help="replace all of Pizzo's existing data")
    args = parser.parse_args()
    engine = make_engine()
    seed(engine, args.end_date, args.reset)
    print(f"Pizzo is ready in {engine.url.render_as_string(hide_password=True)}")


if __name__ == "__main__":
    main()
