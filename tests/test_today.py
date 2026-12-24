"""Today shows what the logic works out from the shop's data, and labels what is still a sample."""
import re
from datetime import datetime

import pytest
from sqlalchemy import select

from conftest import MANAGER, PASSWORD, TODAY
from fme.db import admin_session, shop_session
from fme.dough import dough_plan
from fme.models import Request, Schedule, User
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
    assert "called in sick" not in board


def test_only_the_deal_is_still_a_sample(board):
    assert "Deal live Sample" in board and board.count("Sample") == 2  # the label and the note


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
                 "/goals", "/staff", "/schedule", "/schedule/shifts/new", "/requests"):
        assert boss.get(path).status_code == 200, path
    assert "Not enough sales yet" in boss.get("/today").text
