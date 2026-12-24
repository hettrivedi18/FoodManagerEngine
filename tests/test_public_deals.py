from datetime import timedelta

import pytest

from conftest import MANAGER, TODAY, named
from fme.db import admin_session, shop_session
from fme.models import Deal, MenuItem


@pytest.fixture
def deals(engine, pizzo, other_shop):
    """One deal in every state, and another shop's live deal."""
    with shop_session(engine, pizzo) as session:
        items = [{"menu_item_id": named(session, MenuItem, "Large pepperoni").id, "quantity": 2}]
        for title, status, first, last in [
                ("Live", "live", 0, 3), ("Draft", "draft", 0, 3), ("Ended", "ended", -3, 0),
                ("Over", "live", -9, -1), ("Coming", "live", 1, 9)]:
            session.add(Deal(title=title, items=items, price_cents=3000, status=status, weekdays=[4, 5],
                             starts_on=TODAY + timedelta(days=first), ends_on=TODAY + timedelta(days=last)))
        session.commit()
    with admin_session(engine) as session:
        session.add(Deal(restaurant_id=other_shop[0], title="Theirs", items=[], price_cents=1, status="live",
                         weekdays=[0], starts_on=TODAY, ends_on=TODAY))
        session.commit()


def test_live_deals_only_and_nothing_private(deals, client, nine_am):
    reply = client.get("/r/pizzo/deals.json")
    assert reply.json == {"shop": "Pizzo", "deals": [{
        "title": "Live", "price": "30.00", "currency": "USD", "pies": [{"name": "Large pepperoni", "quantity": 2}],
        "days": ["Friday", "Saturday"], "ends_on": "2026-12-26"}]}
    assert reply.headers["Access-Control-Allow-Origin"] == "*"


def test_each_shop_has_its_own_feed(deals, client, nine_am):
    assert client.get("/r/nobody/deals.json").status_code == 404
    assert client.post("/r/pizzo/deals.json").status_code == 405
    assert [deal["title"] for deal in client.get("/r/other/deals.json").json["deals"]] == ["Theirs"]

def test_too_many_requests(client, pizzo):
    codes = [client.get("/r/pizzo/deals.json").status_code for _ in range(61)]
    assert codes == [200] * 60 + [429]


def test_the_embed_line_and_its_script(client, log_in):
    page = log_in(MANAGER).get("/deals").text
    assert "https://shop.example/static/js/deals-embed.js" in page and "data-shop=&#34;pizzo&#34;" in page
    script = client.get("/static/js/deals-embed.js").text
    assert "innerHTML" not in script and "textContent" in script
