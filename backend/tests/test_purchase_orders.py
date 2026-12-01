"""Suggested purchase orders: par minus on hand, rounded up to whole packs, one per supplier."""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from httpx import AsyncClient

from app.inventory.service import order_line
from tests.conftest import MakeTenant, auth_headers

pytestmark = pytest.mark.anyio
D = Decimal


def test_order_line_rounds_up_to_whole_packs() -> None:
    assert order_line(D(1800), D(12000), D(11340)) == (D(10200), 1, D(11340))
    assert order_line(D(0), D(12000), D(5000)) == (D(12000), 3, D(15000))
    assert order_line(D(2000), D(12000), D(5000)) == (D(10000), 2, D(10000))  # exact fit
    assert order_line(D(500), D(2000), None) == (D(1500), None, D(1500))  # no pack size known
    assert order_line(D(-300), D(2000), None) == (D(2000), None, D(2000))  # below zero = empty
    assert order_line(D(2000), D(2000), D(500)) is None  # at par
    assert order_line(D(2500), D(2000), D(500)) is None


async def test_suggested_orders_group_by_supplier(
    client: AsyncClient, make_tenant: MakeTenant
) -> None:
    headers = auth_headers(await make_tenant())

    async def post(url: str, body: dict[str, Any]) -> Any:
        resp = await client.post(url, json=body, headers=headers)
        assert resp.status_code in (200, 201), resp.text
        return resp.json()

    produce = (await post("/v1/suppliers", {"name": "Produce Co", "phone": "555-0100"}))["id"]
    dairy = (await post("/v1/suppliers", {"name": "Dairy Co"}))["id"]

    async def ingredient(
        name: str, par: int | None, on_hand: int | None, reorder: int | None = None, **extra: Any
    ) -> str:
        body = {"name": name, "base_unit": "g", "par_level": par, "reorder_point": reorder, **extra}
        ing: str = (await post("/v1/ingredients", body))["id"]
        if on_hand is not None:
            count = {
                "id": str(uuid.uuid4()),
                "ingredient_id": ing,
                "counted_qty": str(on_hand),
                "counted_at": datetime.now(UTC).isoformat(),
            }
            await post("/v1/stock/counts", {"counts": [count]})
        return ing

    def price(supplier: str | None, pack_qty: int, cents: int, day: int) -> dict[str, Any]:
        observed = datetime(2026, 11, day, tzinfo=UTC).isoformat()
        return {
            "supplier_id": supplier,
            "pack_qty": pack_qty,
            "pack_price_cents": cents,
            "observed_at": observed,
        }

    # Default supplier Produce Co: its own (older) price wins over Dairy Co's newer one.
    tomatoes = await ingredient("Tomatoes", 12000, 1800, 3000, default_supplier_id=produce)
    await post(f"/v1/ingredients/{tomatoes}/prices", price(produce, 5000, 2000, 1))
    await post(f"/v1/ingredients/{tomatoes}/prices", price(dairy, 11340, 2400, 2))
    # No default supplier: the latest price's supplier is the one to order from.
    paneer = await ingredient("Paneer", 8000, 2400, 4000)
    await post(f"/v1/ingredients/{paneer}/prices", price(dairy, 2000, 4180, 1))
    # Default supplier with no price of its own: another supplier's pack must not price it.
    butter = await ingredient("Butter", 4000, 500, 1500, default_supplier_id=dairy)
    await post(f"/v1/ingredients/{butter}/prices", price(produce, 1000, 900, 3))
    # No price and no supplier: exact shortfall, in the supplier-less order.
    mango = await ingredient("Mango pulp", 1000, 250, 400)
    # Left out: at par, below par but above the reorder point (not due yet), never counted, no par.
    await ingredient("Onion", 5000, 5000, 2000, default_supplier_id=produce)
    await ingredient("Cumin", 5000, 4000, 2000, default_supplier_id=produce)
    await ingredient("Spinach", 5000, None, default_supplier_id=produce)
    await ingredient("Salt", None, 10)

    resp = await client.get("/v1/stock/suggested-orders", headers=headers)
    assert resp.status_code == 200, resp.text
    orders = resp.json()
    assert [(o["supplier_name"], [ln["name"] for ln in o["lines"]]) for o in orders] == [
        ("Dairy Co", ["Butter", "Paneer"]),
        ("Produce Co", ["Tomatoes"]),
        (None, ["Mango pulp"]),
    ]
    dairy_order, produce_order, loose = orders
    assert produce_order["phone"] == "555-0100"
    line = produce_order["lines"][0]
    assert line["ingredient_id"] == tomatoes
    assert line["status"] == "low"
    assert D(line["needed"]) == 10200
    assert (D(line["pack_qty"]), line["packs"], D(line["order_qty"])) == (D(5000), 3, D(15000))
    assert line["cost_cents"] == produce_order["cost_cents"] == 6000
    butter_line, paneer_line = dairy_order["lines"]
    assert (butter_line["packs"], D(butter_line["order_qty"])) == (None, D(3500))
    assert butter_line["pack_qty"] is None and butter_line["cost_cents"] is None
    assert paneer_line["packs"] == 3 and dairy_order["cost_cents"] == 3 * 4180
    mango_line = loose["lines"][0]
    assert mango_line["ingredient_id"] == mango
    assert (mango_line["packs"], D(mango_line["order_qty"])) == (None, D(750))
    assert mango_line["cost_cents"] is None and loose["cost_cents"] == 0


async def test_out_item_orders_full_par_and_tenants_stay_apart(
    client: AsyncClient, make_tenant: MakeTenant
) -> None:
    tenant = await make_tenant()
    mine, theirs = auth_headers(tenant), auth_headers(await make_tenant())
    body = {"name": "Rice", "base_unit": "g", "par_level": 3000, "reorder_point": 1000}
    ing = (await client.post("/v1/ingredients", json=body, headers=mine)).json()["id"]
    count = {
        "id": str(uuid.uuid4()),
        "ingredient_id": ing,
        "counted_qty": "0",
        "counted_at": datetime.now(UTC).isoformat(),
    }
    resp = await client.post("/v1/stock/counts", json={"counts": [count]}, headers=mine)
    assert resp.status_code == 200, resp.text

    orders = (await client.get("/v1/stock/suggested-orders", headers=mine)).json()
    line = orders[0]["lines"][0]
    assert (line["status"], D(line["order_qty"])) == ("out", D(3000))

    other = await client.get("/v1/stock/suggested-orders", headers=theirs)
    assert other.status_code == 200 and other.json() == []  # RLS: never sees my ingredients

    staff = auth_headers(tenant, "staff")  # money and ordering are for managers
    assert (await client.get("/v1/stock/suggested-orders", headers=staff)).status_code == 403
