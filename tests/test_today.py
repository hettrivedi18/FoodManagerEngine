"""Today shows what the logic works out from the shop's data."""
import re
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from conftest import MANAGER, PASSWORD, TODAY, named
from fme.db import admin_session, shop_session
from fme.dough import dough_plan
from fme.models import Deal, MenuItem, Request, Schedule, User
from fme.schedule import working_now
from fme.security import set_password


@pytest.fixture
def board(log_in, nine_am):
    """The seeded Today page as plain text."""
    return plain(log_in(MANAGER).get("/today").text)


def plain(page):
    return " ".join(re.sub(r"<[^>]+>", " ", page).replace("&#34;", '"').replace("&#39;", "'").split())


def test_the_real_tiles(engine, pizzo, board):
    with shop_session(engine, pizzo) as session:
        plan = dough_plan(session, TODAY)
    assert "Wednesday, December 23 Good morning, Maria" in board
    assert f"{plan.to_make['large']} large balls (22 oz)" in board
    assert f"Flour: need {plan.need_lb} lb, have 61 lb {plan.short_lb} lb short" in board
    assert "+18 lb over recipe · about $47" in board
    assert "$1,588 goal $2,000" in board and "✗ $412 under" in board  # Tuesday's seeded sales
    assert "Friday looks like your biggest day" in board and "Not counted yet: Christmas Eve, Christmas Day." in board


def test_the_brief(board):
    assert "Mozzarella is short for Friday." in board
    assert "12 dough balls expire today." in board
    assert '3 "cold pizza" complaints this week, all delivery app after 8 PM.' in board
    assert "Dee Carter called in sick. Thu, Dec 24, 2 PM – 10 PM (Oven)." in board
    assert "Fever" not in board


def test_the_deal_tile_is_real(engine, pizzo, board, log_in):
    assert "Sample" not in board and "No deal is live." in board
    with shop_session(engine, pizzo) as session:
        session.add(Deal(title="2 large pepperoni for $30", price_cents=3000, status="live", weekdays=[2],
                         items=[{"menu_item_id": named(session, MenuItem, "Large pepperoni").id, "quantity": 2}],
                         starts_on=TODAY, ends_on=TODAY + timedelta(days=4)))
        session.commit()
    page = plain(log_in(MANAGER).get("/today").text)
    assert "Ends Sun, Dec 27 Deals 2 large pepperoni for $30 Sold 0 in the last 7 days · food cost 27.1%" in page
    assert "Full price runs 20.3%." in page


def test_the_saved_brief_marks_what_is_done_and_new(board, engine, pizzo, log_in):
    assert "preview, the Morning Check hasn't run yet" in board
    maria = log_in(MANAGER)
    assert maria.post("/today/check").status_code == 302
    assert "checked at 9 AM" in plain(maria.get("/today").text)
    ingredient, packs = re.search(r'name="ingredient_id" value="(\d+)"><input type="hidden" name="packs" value="(\d+)"',
                                  maria.get("/today").text).groups()
    order = maria.post("/orders/add", data={"ingredient_id": ingredient, "packs": packs}).location
    maria.post(f"{order}/advance", data={"to": "approved"})
    maria.post("/deals/new", data={})  # a mistake changes nothing
    page = plain(maria.get("/today").text)
    assert "✓ Done Mozzarella is short for Friday." in page
    assert maria.get(re.search(r'/today/briefs/\d+', maria.get("/today/briefs").text).group()).status_code == 200
    assert "Your morning brief is ready" in maria.get("/alerts").text


def test_working_now_and_the_requests_badge_are_real(board, engine, pizzo, log_in):
    assert "Working now 1 on shift Schedule SA Sam Rivera Dough 8 AM – 2 PM" in board
    assert "Requests 3 waiting" in board  # Dee's sick call, Jo's time off, Marcus's pay advance
    with shop_session(engine, pizzo) as session:
        for shift, _ in [(shift, name) for name, shift in working_now(session, datetime(2026, 12, 23, 14, 0))]:
            session.get(Schedule, shift.schedule_id).status = "draft"
        for request in session.scalars(select(Request)):
            request.status = "approved"
        session.commit()
    page = plain(log_in(MANAGER).get("/today").text)
    assert "Nobody is on shift right now." in page and "waiting Deals" not in page


def test_the_labor_goal_has_a_number(board):
    assert "Labor cost" in board and "Phase E" not in board


def test_add_to_order_takes_two_taps(log_in, nine_am):
    maria = log_in(MANAGER)
    page = maria.get("/today").text
    ingredient, packs = re.search(r'name="ingredient_id" value="(\d+)"><input type="hidden" name="packs" value="(\d+)"',
                                  page).groups()
    order = maria.post("/orders/add", data={"ingredient_id": ingredient, "packs": packs}).location
    assert "Mozzarella" in maria.get(order).text
    assert maria.post(f"{order}/advance", data={"to": "approved"}).status_code == 302
    assert "Mozzarella is short" not in maria.get("/today").text


def test_a_new_shop_opens_every_page(app, engine, other_shop, log_in):
    with admin_session(engine) as session:
        set_password(session, session.get(User, other_shop[1]), PASSWORD)
        session.commit()
    boss = log_in("manager@other.example")
    for path in ("/today", "/dough", "/orders", "/inventory", "/recipes", "/bills", "/bills/new", "/complaints",
                 "/goals", "/staff", "/schedule", "/schedule/shifts/new", "/requests", "/events", "/deals",
                 "/deals/new", "/alerts", "/today/briefs", "/schedule/staffing"):
        assert boss.get(path).status_code == 200, path
    assert "Not enough sales yet" in boss.get("/today").text
