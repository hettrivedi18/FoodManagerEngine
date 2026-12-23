from datetime import time
from decimal import Decimal
from zoneinfo import ZoneInfoNotFoundError

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from fme.db import admin_session, shop_session
from fme.models import Restaurant, RestaurantSettings


def settings(rate="0.0875", **extra):
    return RestaurantSettings(**{
        "sales_tax_rate": Decimal(rate), "time_zone": "America/New_York", "wage_region": "upstate", **extra,
    })


def test_two_restaurants_can_have_different_tax_rates(engine):
    rates = {"a": Decimal("0.0875"), "b": Decimal("0.08875")}
    with admin_session(engine) as session:
        shops = {slug: Restaurant(slug=slug, name=slug) for slug in rates}
        session.add_all(shops.values())
        session.commit()
        ids = {slug: shop.id for slug, shop in shops.items()}
    for slug, rate in rates.items():
        with shop_session(engine, ids[slug]) as session:
            session.add(settings(rate))
            session.commit()
    for slug, rate in rates.items():
        with shop_session(engine, ids[slug]) as session:
            assert session.scalars(select(RestaurantSettings.sales_tax_rate)).all() == [rate]


def test_pizzo_settings(engine, pizzo):
    with shop_session(engine, pizzo) as session:
        row = session.scalars(select(RestaurantSettings)).one()
        assert (row.time_zone, row.wage_region) == ("America/New_York", "upstate")
        assert row.morning_check_time == time(9, 0)
        assert row.sales_tax_confirmed_at is None  # still a placeholder


def test_one_row_per_restaurant(engine, pizzo):
    with shop_session(engine, pizzo) as session:
        session.add(settings())
        with pytest.raises(IntegrityError):
            session.flush()


def test_bad_values_are_refused():
    with pytest.raises(ValueError, match="fraction"):
        settings("8.75")
    with pytest.raises(ZoneInfoNotFoundError):
        settings(time_zone="America/Bufalo")
