from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from conftest import MANAGER, TODAY, add_sales, named, user
from fme.deals import delete_draft, discounts, end_deal, go_live, profit, save_deal, state
from fme.forecast import forecast
from fme.goals import food_cost_percent, sales_dollars, sold
from fme.inventory import save_sales
from fme.forecast import Choice
from fme.models import AuditLog, Deal, DealSale, Ingredient, MenuItem
from fme.shop import Problem

YESTERDAY, SATURDAY = TODAY - timedelta(days=1), TODAY + timedelta(days=3)
EVERY_DAY = range(7)


def make(session, pie="Large pepperoni", count=2, cents=3000, starts=YESTERDAY, ends=SATURDAY, weekdays=EVERY_DAY):
    return save_deal(session, None, "2 large pepperoni for $30", {named(session, MenuItem, pie).id: count}, cents,
                     starts, ends, weekdays, TODAY)


def live(session, **values):
    deal = make(session, **values)
    go_live(session, deal, profit(session, deal).stamp, None, TODAY)
    session.flush()
    return deal


def test_the_plans_profit_check(quiet):
    check = profit(quiet, make(quiet))
    assert (f"{check.cost:.2f}", check.percent, check.full_percent) == ("8.12", Decimal("27.1"), Decimal("20.3"))
    assert check.price == 30 and check.full_price == Decimal("39.98")


def test_it_cannot_go_live_unchecked_or_after_a_price_change(quiet):
    deal = make(quiet)
    seen = profit(quiet, deal).stamp
    named(quiet, Ingredient, "Mozzarella").pack_price_cents += 600
    for stamp in (None, "", seen):
        with pytest.raises(Problem, match="Check the profit first"):
            go_live(quiet, deal, stamp, None, TODAY)
    assert deal.status == "draft"
    go_live(quiet, deal, profit(quiet, deal).stamp, None, TODAY)
    assert deal.status == "live"


def test_deal_orders_count_at_the_deal_price(quiet):
    """One order: sales $30.00, food cost 27.1%."""
    deal, pie = live(quiet), named(quiet, MenuItem, "Large pepperoni").id
    save_sales(quiet, YESTERDAY, {pie: 2}, TODAY, {deal.id: 1})
    pies, off = sold(quiet, YESTERDAY, YESTERDAY), discounts(quiet, YESTERDAY, YESTERDAY)
    assert sales_dollars(pies, off) == Decimal("30.00") and food_cost_percent(pies, off) == Decimal("27.1")
    save_sales(quiet, YESTERDAY, {pie: 5}, TODAY, {deal.id: 2})  # plus one at $19.99
    assert sales_dollars(sold(quiet, YESTERDAY, YESTERDAY), discounts(quiet, YESTERDAY, YESTERDAY)) == Decimal("79.99")


def test_deal_pies_must_be_among_the_pies_sold(quiet):
    deal, pie = live(quiet), named(quiet, MenuItem, "Large pepperoni").id
    with pytest.raises(Problem, match="include 6 Large pepperoni, but only 5"):
        save_sales(quiet, YESTERDAY, {pie: 5}, TODAY, {deal.id: 3})
    with pytest.raises(Problem, match="didn't run"):
        save_sales(quiet, YESTERDAY - timedelta(days=1), {pie: 5}, TODAY, {deal.id: 1})


def test_a_deal_moves_from_draft_to_ended(quiet):
    deal = live(quiet)
    assert [state(deal, day) for day in (YESTERDAY - timedelta(days=1), TODAY, SATURDAY, SATURDAY + timedelta(days=1))
            ] == ["coming", "live", "live", "ended"]
    with pytest.raises(Problem):
        delete_draft(quiet, deal)
    end_deal(quiet, deal, None, TODAY)
    assert (deal.status, deal.ends_on) == ("ended", TODAY)
    later = live(quiet, starts=TODAY + timedelta(days=1))
    end_deal(quiet, later, None, TODAY)  # it never ran
    assert later.status == "draft"


def test_mistakes(quiet):
    for wrong in ({"count": 0}, {"count": 21}, {"cents": 0}, {"ends": YESTERDAY - timedelta(days=1)},
                  {"starts": YESTERDAY - timedelta(days=9), "ends": YESTERDAY}, {"weekdays": []},
                  {"starts": TODAY, "ends": TODAY, "weekdays": [0]}):
        with pytest.raises(Problem):
            make(quiet, **wrong)


def usual_weeks(session, days=84):
    for n in range(1, days + 1):
        add_sales(session, TODAY - timedelta(days=n), large_cheese=20, large_pepperoni=40)


def pepperoni(session, day=SATURDAY):
    result = forecast(session, [day], TODAY)[day]
    return result.pies[named(session, MenuItem, "Large pepperoni")], result


def test_a_first_deal_without_past_deals_is_not_counted(quiet):
    usual_weeks(quiet)
    live(quiet, starts=TODAY)
    pies, result = pepperoni(quiet)
    assert pies == 40 and result.not_counted == ["2 large pepperoni for $30"]


def past_tuesday_deal(session, pie, pies):
    """Four Tuesdays with `pies` sold."""
    item = named(session, MenuItem, pie)
    session.add(Deal(title="Tuesdays", items=[{"menu_item_id": item.id, "quantity": 1}], price_cents=1500,
                     weekdays=[1], status="ended", starts_on=TODAY - timedelta(days=57),
                     ends_on=TODAY - timedelta(days=36)))
    for days in (57, 50, 43, 36):
        save_sales(session, TODAY - timedelta(days=days), {item.id: pies}, TODAY)


def test_a_first_deal_uses_the_lift_of_past_deals(quiet):
    usual_weeks(quiet)
    past_tuesday_deal(quiet, "Large cheese", 30)  # 1.5 times the usual 20
    draft = make(quiet, starts=TODAY)
    assert pepperoni(quiet)[0] == 40  # drafts change nothing
    go_live(quiet, draft, profit(quiet, draft).stamp, None, TODAY)
    quiet.flush()
    pies, result = pepperoni(quiet)
    assert pies == 60
    assert result.why[0] == "+33% large pies: 2 large pepperoni for $30 (an estimate from your past deals)"  # 60 -> 80


def test_a_pies_own_past_deals_are_learned(quiet, monkeypatch):
    monkeypatch.setattr("fme.forecast.best", lambda _: Choice("boosting"))  # the only method that learns them
    usual_weeks(quiet)
    past_tuesday_deal(quiet, "Large pepperoni", 80)
    live(quiet, starts=TODAY, ends=TODAY + timedelta(days=7))
    pies, result = pepperoni(quiet, TODAY + timedelta(days=6))  # Tuesday
    assert 78 <= pies <= 82 and "estimate" not in result.why[0]


def test_creating_checking_and_publishing_on_the_web(quiet, log_in, nine_am, engine):
    maria, pie = log_in(MANAGER), named(quiet, MenuItem, "Large pepperoni").id
    form = {"title": "2 large pepperoni for $30", "price": "30", f"pies_{pie}": "2", "starts_on": YESTERDAY,
            "ends_on": SATURDAY, **{f"weekday_{day}": "on" for day in range(7)}}
    assert maria.post("/deals/new", data={**form, "price": "cheap"}).status_code == 400
    address = maria.post("/deals/new", data=form).location
    page = maria.get(address).text
    assert "27.1%" in page and "20.3%" in page and "$8.12" in page
    assert maria.post(f"{address}/live").status_code == 400
    stamp = page.split('name="checked" value="')[1].split('"')[0]
    assert maria.post(f"{address}/live", data={"checked": stamp}).status_code == 302
    assert "✓ Live" in maria.get("/deals").text
    assert maria.post(f"{address}/edit", data=form).status_code == 400  # only drafts change
    assert maria.get(f"{address}/edit").status_code == 302
    entry = quiet.scalar(select(AuditLog).where(AuditLog.action == "deal_live"))
    assert entry.user_id == user(engine, MANAGER).id and entry.details["food_cost_pct"] == "27.1"

    deal_id = quiet.scalar(select(Deal.id))
    assert "2 large pepperoni for $30" in maria.get(f"/inventory?sold_on={YESTERDAY}").text
    sale = {"sold_on": YESTERDAY, f"sold_{pie}": "2"}
    assert maria.post("/inventory/sales", data={**sale, f"deal_{deal_id}": "2"}).status_code == 400
    assert quiet.scalar(select(DealSale)) is None
    assert maria.post("/inventory/sales", data={**sale, f"deal_{deal_id}": "1"}).status_code == 302
    assert quiet.scalar(select(DealSale.quantity)) == 1
    assert maria.post(f"{address}/end").status_code == 302
