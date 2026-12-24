"""The four v1 MCP tools still work, on their own v1 database, and v2's get_morning_brief."""
import asyncio
import json

import pytest
from fastmcp import Client

import database
import server
from conftest import TODAY
from fme.db import shop_session
from fme.morning import run_morning_check

STOCK = {"item_id", "name", "quantity", "unit", "expiry_date", "reorder_threshold"}
FORECAST = {"item_id", "name", "predicted_quantity"}
ORDER = {"item_id", "name", "current_quantity", "predicted_quantity", "recommended_order_qty", "is_waste_risk"}
SATURDAY = {"target_date": "2026-12-26"}


@pytest.mark.parametrize("tool, arguments, names, fields", [
    ("get_inventory", {}, {"Chicken", "Rice", "Tomatoes", "Milk"}, STOCK),
    ("check_waste_risk", {}, {"Tomatoes", "Milk"}, STOCK),
    ("predict_demand", SATURDAY, {"Chicken", "Rice", "Tomatoes", "Milk"}, FORECAST),
    ("recommend_order", SATURDAY, {"Chicken", "Rice", "Tomatoes", "Milk"}, ORDER),
])
def test_v1_tool(tmp_path, monkeypatch, tool, arguments, names, fields):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "v1.db"))
    database.init_db()
    database.seed_sample_data()

    async def call():
        async with Client(server.mcp) as client:
            return await client.call_tool(tool, arguments)

    rows = json.loads(asyncio.run(call()).content[0].text)
    assert {row["name"] for row in rows} == names
    assert all(set(row) == fields for row in rows)


def morning_brief():
    async def call():
        async with Client(server.mcp) as client:
            return await client.call_tool("get_morning_brief", {})
    return json.loads(asyncio.run(call()).content[0].text)


def test_morning_brief_is_read_from_the_shop_in_the_settings(engine, pizzo, other_shop, monkeypatch, nine_am):
    monkeypatch.delenv("MCP_SHOP_SLUG", raising=False)
    assert "Set MCP_SHOP_SLUG" in morning_brief()["message"]
    monkeypatch.setenv("MCP_SHOP_SLUG", "pizzo")
    assert "hasn't run yet" in morning_brief()["message"]
    with shop_session(engine, pizzo) as session:
        run_morning_check(session, TODAY)
        session.commit()
    brief = morning_brief()
    assert (brief["shop"], brief["date"], brief["is_today"]) == ("Pizzo", "2026-12-23", True)
    assert "Mozzarella is short for Friday." in " ".join(brief["lines"])
    assert "Fever" not in str(brief)  # why someone is sick stays in Requests
    monkeypatch.setenv("MCP_SHOP_SLUG", "other")
    assert "hasn't run yet" in morning_brief()["message"]


def test_only_the_known_read_only_tools_exist():
    """AI tools may read data or create drafts, never approve or change it. Review any addition."""
    async def names():
        async with Client(server.mcp) as client:
            return {tool.name for tool in await client.list_tools()}

    assert asyncio.run(names()) == {"get_inventory", "check_waste_risk", "predict_demand", "recommend_order",
                                    "get_morning_brief"}
