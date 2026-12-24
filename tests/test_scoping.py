from decimal import Decimal

import pytest
from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from fme.db import ScopeError, ShopSession, admin_session, shop_session
from fme.models import (
    Base, Ingredient, Recipe, RecipeLine, Restaurant, Setting, ShopOwned,
)


def flour(**extra):
    return Ingredient(name="Flour", unit="lb", pack_label="bag", pack_size=Decimal(50),
                      pack_price_cents=2400, **extra)


@pytest.fixture
def shops(engine):
    """Restaurants A and B, each with one ingredient of the same name."""
    with admin_session(engine) as session:
        a, b = Restaurant(slug="a", name="A"), Restaurant(slug="b", name="B")
        session.add_all([a, b])
        session.flush()
        items = [flour(restaurant_id=a.id), flour(restaurant_id=b.id)]
        session.add_all(items)
        session.commit()
        return a.id, b.id, items[0].id, items[1].id


@pytest.fixture
def as_a(engine, shops):
    with shop_session(engine, shops[0]) as session:
        yield session


def b_price(engine, shops):
    with admin_session(engine) as session:
        return session.get(Ingredient, shops[3]).pack_price_cents


def test_a_cannot_read_b(as_a, shops):
    a, b, a_item, b_item = shops
    assert [i.id for i in as_a.scalars(select(Ingredient))] == [a_item]
    assert as_a.get(Ingredient, b_item) is None
    assert as_a.scalars(select(Ingredient).where(Ingredient.restaurant_id == b)).all() == []
    assert as_a.scalars(select(Ingredient.id)).all() == [a_item]
    assert as_a.scalar(select(func.count()).select_from(Ingredient)) == 1
    assert as_a.scalars(select(aliased(Ingredient).id)).all() == [a_item]
    assert as_a.query(Ingredient).count() == 1
    assert [r.id for r in as_a.scalars(select(Restaurant))] == [a]


def test_each_session_uses_its_own_restaurant(engine, shops):
    # Guards against the filter being cached with the first restaurant's id.
    a, b, a_item, b_item = shops
    for shop, item in [(a, a_item), (b, b_item), (a, a_item)]:
        with shop_session(engine, shop) as session:
            assert session.scalars(select(Ingredient.id)).all() == [item]


def test_a_cannot_update_or_delete_b(engine, as_a, shops):
    b_item = shops[3]
    as_a.execute(update(Ingredient).where(Ingredient.id == b_item).values(pack_price_cents=1))
    as_a.execute(delete(Ingredient).where(Ingredient.id == b_item))
    as_a.commit()
    assert b_price(engine, shops) == 2400


def test_a_cannot_save_rows_for_b(as_a, shops):
    as_a.add(flour(restaurant_id=shops[1]))
    with pytest.raises(ScopeError):
        as_a.flush()


def test_a_cannot_move_a_row_to_b(as_a, shops):
    with pytest.raises(ScopeError):
        as_a.execute(update(Ingredient).values(restaurant_id=shops[1]))
    as_a.get(Ingredient, shops[2]).restaurant_id = shops[1]
    with pytest.raises(ScopeError):
        as_a.flush()


@pytest.mark.parametrize("action", ["change", "steal", "delete"])
def test_a_cannot_write_an_object_loaded_by_b(engine, as_a, shops, action):
    with shop_session(engine, shops[1]) as session:
        item = session.get(Ingredient, shops[3])
    if action == "change":
        item.pack_price_cents = 1
    if action == "steal":
        item.restaurant_id = shops[0]
    as_a.delete(item) if action == "delete" else as_a.add(item)
    with pytest.raises(ScopeError):
        as_a.flush()


def test_a_cannot_link_to_b(as_a, shops):
    recipe = Recipe(name="Pie", size="large", dough_ball_oz=Decimal(22))
    as_a.add(recipe)
    as_a.flush()
    as_a.add(RecipeLine(recipe_id=recipe.id, ingredient_id=shops[3], portion=Decimal(1), unit="oz"))
    with pytest.raises(IntegrityError):
        as_a.flush()


def test_new_rows_get_the_sessions_restaurant(as_a, shops):
    recipe = Recipe(name="Pie", size="large", dough_ball_oz=Decimal(22))
    as_a.add(recipe)
    as_a.flush()
    assert recipe.restaurant_id == shops[0]


def test_unfilterable_statements_are_refused(as_a, shops):
    for statement in [
        text("SELECT * FROM ingredients"),
        select(Ingredient.__table__),
        insert(Ingredient).values(name="x"),
    ]:
        with pytest.raises(ScopeError):
            as_a.execute(statement)
    with pytest.raises(ScopeError):
        as_a.execute(update(Ingredient), [{"id": shops[3], "pack_price_cents": 1}])
    with pytest.raises(ScopeError):
        as_a.bulk_update_mappings(Ingredient, [{"id": shops[3], "pack_price_cents": 1}])


def test_shared_tables_are_read_only(as_a):
    assert as_a.scalars(select(Setting)).all() == []
    with pytest.raises(ScopeError):
        as_a.execute(delete(Setting))
    with pytest.raises(ScopeError):
        as_a.execute(update(Restaurant).values(name="x"))


def test_a_session_needs_a_restaurant(engine):
    with pytest.raises(ScopeError):
        shop_session(engine, None)
    with pytest.raises(TypeError):
        ShopSession(engine)


def test_every_table_except_settings_is_scoped():
    unscoped = {m.local_table.name for m in Base.registry.mappers if not issubclass(m.class_, ShopOwned)}
    assert unscoped == {"settings", "restaurants"}
    assert len(Base.metadata.tables) == 29
