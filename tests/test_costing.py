from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import StatementError

from fme.costing import food_cost_pct, recipe_cost, round_half_up
from fme.db import shop_session
from fme.models import Ingredient, MenuItem


@pytest.fixture
def session(engine, pizzo):
    with shop_session(engine, pizzo) as session:
        yield session


def pie(session, name):
    return session.scalars(select(MenuItem).where(MenuItem.name == name)).one()


@pytest.mark.parametrize("name, cost, percent", [
    ("Large cheese", "3.35", "18.6"),
    ("Large pepperoni", "4.06", "20.3"),
    ("Medium cheese", "2.09", "14.9"),
    ("Medium pepperoni", "2.56", "16.5"),
])
def test_cost_table(session, name, cost, percent):
    item = pie(session, name)
    assert recipe_cost(item.recipe) == Decimal(cost)
    assert food_cost_pct(item) == Decimal(percent)


def test_mozzarella_up_30_cents_a_pound(session):
    mozzarella = session.scalars(select(Ingredient).where(Ingredient.name == "Mozzarella")).one()
    before = mozzarella.unit_cost
    mozzarella.pack_price_cents += 600  # 20 lb pack
    session.flush()
    session.expire_all()
    assert mozzarella.unit_cost - before == Decimal("0.30")
    large = pie(session, "Large cheese")
    assert recipe_cost(large.recipe) == Decimal("3.57")
    assert food_cost_pct(large) == Decimal("19.8")


def test_rounding_is_half_up():
    assert round_half_up(Decimal("2.665"), 2) == Decimal("2.67")
    assert round_half_up(Decimal("2.675"), 2) == Decimal("2.68")
    assert round_half_up(Decimal("2.6749"), 2) == Decimal("2.67")


@pytest.mark.parametrize("column, value", [("pack_price_cents", 24.5), ("pack_size", 50.5)])
def test_floats_are_refused(session, column, value):
    setattr(session.scalars(select(Ingredient)).first(), column, value)
    with pytest.raises(StatementError, match="TypeError"):
        session.flush()


def test_weight_cannot_be_priced_per_box(session):
    recipe = pie(session, "Large cheese").recipe
    box = next(line for line in recipe.lines if line.ingredient.name == "Large box")
    box.unit = "oz"
    with pytest.raises(ValueError, match="convert"):
        recipe_cost(recipe)
