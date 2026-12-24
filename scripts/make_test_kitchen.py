"""Create "Pizzo Test Kitchen", a second shop for trying the app on outside data. Pizzo isn't touched.

    pip install -r demo/requirements.txt
    python -m scripts.make_test_kitchen            # --reset replaces this shop's data
    python -m fme.set_password manager@test-kitchen.example

Its menu is every pizza and size in scripts/make_pizzaplace_csv.py, at that data's prices. Recipes and
ingredient costs are placeholders, so its food cost, flour and orders mean nothing. It uses the real
date and starts without sales: upload the CSV in the Forecast tab.
"""
import argparse
from decimal import Decimal

from sqlalchemy import select

from fme.costing import CHEESE, FLOUR, FLOUR_SHARE, YEAST
from fme.db import admin_session, make_engine, shop_session
from fme.models import Ingredient, MenuItem, Recipe, RecipeLine, Restaurant, RestaurantSettings, StaffProfile, User
from fme.ny_rules import install
from fme.seed import PLACEHOLDER_TAX_RATE, clear
from fme.shop import shop_today

SLUG, NAME, EMAIL = "pizzo-test-kitchen", "Pizzo Test Kitchen", "manager@test-kitchen.example"
PORTIONS = {  # size: ounces of dough, sauce and mozzarella, and the price of 50 boxes in cents
    "small": (9, 3, 5, 1600), "medium": (13, 4, 7, 2000), "large": (22, 6, 12, 2750),
    "xl": (28, 8, 15, 3500), "xxl": (36, 10, 19, 4500),
}
INGREDIENTS = [  # name, unit, pack label, pack size, pack price in cents
    (FLOUR, "lb", "50 lb bag", 50, 2400), ("Pizza sauce", "oz", "#10 can (105 oz)", 105, 700),
    (CHEESE, "lb", "4 x 5 lb bags", 20, 5200), (YEAST, "each", "per dough ball", 1, 5),
]


def fill(session, pizzas):
    def save(row):
        session.add(row)
        session.flush()  # assigns the id for the rows that follow
        return row

    save(RestaurantSettings(sales_tax_rate=PLACEHOLDER_TAX_RATE, time_zone="America/New_York", wage_region="upstate"))
    manager = save(User(email=EMAIL, name="Test Manager", role="manager"))
    save(StaffProfile(user_id=manager.id, job="pizza_maker", hourly_wage_cents=None, hired_on=shop_today(session)))
    boxes = [(f"{size.capitalize()} box", "each", "50 bundle", 50, price) for size, (*_, price) in PORTIONS.items()]
    stock = {name: save(Ingredient(name=name, unit=unit, pack_label=label, pack_size=Decimal(size), pack_price_cents=price))
             for name, unit, label, size, price in INGREDIENTS + boxes}
    for (item, size_name), price in pizzas.items():
        size, name = size_name.lower(), f"{size_name} {item}"
        dough, sauce, cheese, _ = PORTIONS[size]
        recipe = save(Recipe(name=name, size=size, dough_ball_oz=Decimal(dough)))
        for ingredient, portion, unit in (
                (FLOUR, dough * FLOUR_SHARE, "oz"), ("Pizza sauce", sauce, "oz"), (CHEESE, cheese, "oz"),
                (YEAST, 1, "each"), (f"{size.capitalize()} box", 1, "each")):
            save(RecipeLine(recipe_id=recipe.id, ingredient_id=stock[ingredient].id, portion=Decimal(portion), unit=unit))
        save(MenuItem(recipe_id=recipe.id, name=name, price_cents=round(Decimal(str(price)) * 100)))


def make(engine, pizzas, reset=False):
    """Returns the shop's id. `pizzas` maps (item, size) to a price in dollars."""
    with engine.begin() as connection:
        with admin_session(connection) as admin:
            install(admin)
            shop = admin.scalar(select(Restaurant).where(Restaurant.slug == SLUG))
            if shop and not reset:
                raise SystemExit(f"{NAME} already exists. Use --reset to replace all of its data.")
            if not shop:
                shop = Restaurant(slug=SLUG, name=NAME)
                admin.add(shop)
                admin.flush()
            shop_id = shop.id
            with shop_session(connection, shop_id) as session:
                clear(session)
                fill(session, pizzas)
                session.commit()
            admin.commit()
    return shop_id


def main():
    parser = argparse.ArgumentParser(description=f"Create {NAME}.")
    parser.add_argument("--reset", action="store_true", help="replace all of this shop's data")
    args = parser.parse_args()
    from scripts.make_pizzaplace_csv import menu  # here, so the tests don't need great_tables
    make(make_engine(), menu(), args.reset)
    print(f"{NAME} is ready. Set its password: python -m fme.set_password {EMAIL}")


if __name__ == "__main__":
    main()
