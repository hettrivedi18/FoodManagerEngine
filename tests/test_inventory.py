from datetime import timedelta
from decimal import Decimal

import pytest

from conftest import MANAGER, TODAY, add_count, add_sales, named
from fme.costing import round_half_up
from fme.inventory import cheese_check, find_ingredient, on_hand, save_counts, save_sales, shortages
from fme.models import DailySale, Ingredient, MenuItem, Order, OrderLine, Supplier
from fme.shop import Problem
from fme.web.today_data import whole_dollars

START, END = TODAY - timedelta(days=8), TODAY - timedelta(days=1)


def deliver(session, day, name, packs, arrived=None, status="received"):
    item = named(session, Ingredient, name)
    order = Order(supplier_id=named(session, Supplier, "Lakeside Foods").id, status=status, received_on=day)
    session.add(order)
    session.flush()
    session.add(OrderLine(order_id=order.id, ingredient_id=item.id, packs=packs, pack_size=item.pack_size,
                          pack_price_cents=item.pack_price_cents,
                          packs_received=(packs if arrived is None else arrived) if status == "received" else None))
    session.flush()


def a_week_of_cheese(session):
    """400 large cheese pies should use 300 lb: 50 a day, and 100 on the last day."""
    for days in range(1, 8):
        add_sales(session, START + timedelta(days=days), large_cheese=50 if days < 7 else 100)
    add_count(session, START, "Mozzarella", 60)


def test_18_lb_over_recipe_is_about_47_dollars(quiet):
    a_week_of_cheese(quiet)
    deliver(quiet, START + timedelta(days=2), "Mozzarella", 14)  # 280 lb
    add_count(quiet, END, "Mozzarella", 22)
    check = cheese_check(quiet, TODAY)
    assert (check.start, check.end, check.missing_days) == (START, END, [])
    assert (check.recipe, check.used, check.over) == (300, 318, 18)
    assert round_half_up(check.cost, 2) == Decimal("46.80")
    assert whole_dollars(check.cost) == "$47"


def test_only_packs_that_arrived_count(quiet):
    a_week_of_cheese(quiet)
    deliver(quiet, START, "Mozzarella", 5)  # already in the opening count
    deliver(quiet, END, "Mozzarella", 14, arrived=13)
    deliver(quiet, None, "Mozzarella", 9, status="sent")
    add_count(quiet, END, "Mozzarella", 22)
    assert cheese_check(quiet, TODAY).used == 298


def test_cheese_check_needs_two_counts_and_names_days_without_sales(quiet):
    assert cheese_check(quiet, TODAY) is None
    add_count(quiet, START, "Mozzarella", 60)
    assert cheese_check(quiet, TODAY) is None
    add_count(quiet, END, "Mozzarella", 50)
    add_sales(quiet, END, large_cheese=1)
    assert len(cheese_check(quiet, TODAY).missing_days) == 6


def test_daily_counts_still_compare_a_whole_week(quiet):
    for days in range(12):
        add_count(quiet, END - timedelta(days=days), "Mozzarella", 60)
    assert cheese_check(quiet, TODAY).start == START


def test_a_recount_replaces_the_first_count(quiet):
    add_count(quiet, END, "Mozzarella", 99)
    add_count(quiet, END, "Mozzarella", 22)
    assert on_hand(quiet, find_ingredient(quiet, "Mozzarella"), TODAY).quantity == 22


def test_stock_on_hand(quiet):
    sauce = find_ingredient(quiet, "Pizza sauce")
    assert on_hand(quiet, sauce, TODAY).quantity is None
    add_count(quiet, START, "Pizza sauce", 500)
    deliver(quiet, END, "Pizza sauce", 2)  # 210 oz
    add_sales(quiet, END, large_cheese=10, medium_cheese=5)  # 60 + 20 oz
    assert on_hand(quiet, sauce, TODAY).quantity == 630


def test_short_mozzarella(quiet):
    # 20 large cheese a day for 3 days need 45 lb.
    for days in range(1, 29):
        add_sales(quiet, TODAY - timedelta(days=days), large_cheese=20)
    add_count(quiet, END, "Mozzarella", 22)
    through = TODAY + timedelta(days=2)
    [short] = shortages(quiet, TODAY, through)
    assert (short.ingredient.name, short.have, short.need, short.packs) == ("Mozzarella", 22, 45, 2)
    deliver(quiet, None, "Mozzarella", 1, status="sent")  # 20 lb on the way
    assert shortages(quiet, TODAY, through)[0].packs == 1
    add_sales(quiet, TODAY, large_cheese=20)  # today is done: 7 lb left, 2 days to go
    [short] = shortages(quiet, TODAY, through)
    assert (short.have, short.need, short.packs) == (7, 30, 1)


def test_saving_sales_and_counts(quiet):
    pie = named(quiet, MenuItem, "Large cheese").id
    save_sales(quiet, END, {pie: 10}, TODAY)
    save_sales(quiet, END, {pie: 12}, TODAY)
    assert [sale.quantity for sale in quiet.query(DailySale)] == [12]
    for wrong in (lambda: save_sales(quiet, TODAY + timedelta(days=1), {pie: 1}, TODAY),
                  lambda: save_sales(quiet, END, {}, TODAY), lambda: save_counts(quiet, END, {}, TODAY),
                  lambda: save_counts(quiet, TODAY + timedelta(days=1), {1: Decimal(1)}, TODAY)):
        with pytest.raises(Problem):
            wrong()


def test_inventory_page_saves_and_explains_mistakes(quiet, log_in, nine_am):
    maria = log_in(MANAGER)
    pie, cheese = named(quiet, MenuItem, "Large cheese").id, named(quiet, Ingredient, "Mozzarella").id
    assert maria.post("/inventory/sales", data={"sold_on": END, f"sold_{pie}": "31"}).status_code == 302
    assert 'value="31"' in maria.get(f"/inventory?sold_on={END}").text
    assert maria.post("/inventory/counts", data={"counted_on": TODAY, f"count_{cheese}": "22.5"}).status_code == 302
    assert "About 22.5 lb" in maria.get("/inventory").text
    for bad in ("-1", "1e3", "NaN", "3.5", "lots"):
        page = maria.post("/inventory/sales", data={"sold_on": END, f"sold_{pie}": bad})
        assert page.status_code == 400 and 'role="alert"' in page.text, bad
