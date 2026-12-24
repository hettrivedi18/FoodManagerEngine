"""Pizzo Test Kitchen: a second shop, with five sizes."""

from io import BytesIO

import pytest
from sqlalchemy import select

from conftest import MANAGER
from fme.db import shop_session
from fme.models import DailySale, MenuItem
from fme.set_password import set_manager_password
from scripts.make_test_kitchen import EMAIL, make

SIZES = ("Small", "Medium", "Large", "XL", "XXL")
PIZZAS = {("The Greek", size): 12 + n for n, size in enumerate(SIZES)} | {("Big Meat", "Small"): 12}


@pytest.fixture
def kitchen(app, engine, nine_am, log_in):
    shop = make(engine, PIZZAS)
    set_manager_password(engine, EMAIL, "correct horse battery")
    return shop, log_in(EMAIL)


def test_all_sizes_match_and_forecast_tomorrow_and_next_week(engine, kitchen):
    shop, browser = kitchen
    lines = "".join(f"2026-12-{day:02},{item},{size},{4 + n}\n" for day in range(1, 23)
                    for n, (item, size) in enumerate(PIZZAS))
    reply = browser.post("/forecast/upload", data={
        "file": (BytesIO(("date,item,size,quantity\n" + lines).encode()), "a.csv")})
    page = browser.get(reply.location).text
    assert "Save and train" in page and '<option value="">Choose…</option>' in page
    with shop_session(engine, shop) as session:
        items = {(item.name): item.id for item in session.scalars(select(MenuItem))}
    # The preview lists names in order: big meat, then the greek by size.
    names = sorted((item.lower(), size.lower()) for item, size in PIZZAS)
    by_name = {(item.lower(), size.lower()): items[f"{size} {item}"] for item, size in PIZZAS}
    assert page.count(" selected>") == len(PIZZAS)
    browser.post(reply.location, data={f"match_{n}": by_name[name] for n, name in enumerate(names)})
    with shop_session(engine, shop) as session:
        assert session.query(DailySale).count() == 22 * len(PIZZAS)
    page = browser.get("/forecast?day=2026-12-24").text
    assert "8 XXL + 7 XL + 6 large + 5 medium + 13 small dough balls." in page
    assert "Demo mode" not in page and 'min="2026-12-23" max="2027-01-06"' in page
    assert "273" in browser.get("/forecast/week").text  # 39 pies a day


def test_pizzo_keeps_its_data_and_its_two_sizes(engine, pizzo, kitchen, log_in):
    def pizzos():
        with shop_session(engine, pizzo) as session:
            return [(row.sold_on, row.menu_item_id, row.quantity) for row in session.scalars(select(DailySale))]
    before = pizzos()
    make(engine, PIZZAS, reset=True)
    assert pizzos() == before
    page = log_in(MANAGER).get("/dough").text
    assert "large balls" in page and "medium balls" in page and "XL" not in page and "small balls" not in page
    with pytest.raises(SystemExit, match="already exists"):
        make(engine, PIZZAS)
