"""Stock: idempotent movements, count deltas against on hand at the count's time, the
low-stock alert firing once per crossing, and sale usage following the order's versions."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app import jobs
from app.config import MigrationSettings
from app.db import SessionLocal, set_tenant
from app.inventory import service as inventory
from app.inventory.service import stock_status
from app.orders import service as orders
from tests.conftest import MakeTenant, auth_headers

pytestmark = pytest.mark.anyio
T0 = datetime(2026, 11, 20, 15, 0, tzinfo=UTC)


def at(hours: float) -> str:
    return (T0 + timedelta(hours=hours)).isoformat()


@pytest.fixture
async def tenant(make_tenant: MakeTenant) -> tuple[UUID, dict[str, str]]:
    tenant_id = await make_tenant()
    return tenant_id, auth_headers(tenant_id)


async def ingredient(client: AsyncClient, headers: dict[str, str], **extra: Any) -> str:
    body = {"name": f"Tomatoes {uuid.uuid4().hex[:6]}", "base_unit": "g", **extra}
    resp = await client.post("/v1/ingredients", json=body, headers=headers)
    assert resp.status_code == 201, resp.text
    return str(resp.json()["id"])


def move(ing: str, kind: str, delta: int, hours: float) -> dict[str, Any]:
    return {
        "id": str(uuid.uuid4()),
        "ingredient_id": ing,
        "kind": kind,
        "delta": str(delta),
        "occurred_at": at(hours),
    }


def count(ing: str, qty: int, hours: float) -> dict[str, Any]:
    return {
        "id": str(uuid.uuid4()),
        "ingredient_id": ing,
        "counted_qty": str(qty),
        "counted_at": at(hours),
    }


async def on_hand(client: AsyncClient, headers: dict[str, str], ing: str) -> dict[str, Any]:
    rows = (await client.get("/v1/stock", headers=headers)).json()
    return next(r for r in rows if r["ingredient_id"] == ing)


async def qty(client: AsyncClient, headers: dict[str, str], ing: str) -> Decimal:
    return Decimal((await on_hand(client, headers, ing))["on_hand"])


async def drain(*kinds: str) -> None:
    while await jobs.run_once(list(kinds)) is not None:
        pass


def test_status() -> None:
    assert stock_status(None, Decimal(5)) == "untracked"
    assert stock_status(Decimal(0), Decimal(5)) == "out"
    assert stock_status(Decimal(4), Decimal(5)) == "low"
    assert stock_status(Decimal(5), Decimal(5)) == "ok"
    assert stock_status(Decimal(4), None) == "ok"


async def test_movement_batch_is_idempotent(
    client: AsyncClient, tenant: tuple[UUID, dict[str, str]]
) -> None:
    _, headers = tenant
    ing = await ingredient(client, headers)
    assert (await on_hand(client, headers, ing))["status"] == "untracked"

    batch = {"movements": [move(ing, "receipt", 5000, 0), move(ing, "transfer", -300, 1)]}
    first = await client.post("/v1/stock/movements", json=batch, headers=headers)
    assert first.status_code == 200, first.text
    again = await client.post("/v1/stock/movements", json=batch, headers=headers)
    assert again.json() == first.json()  # the phone retried: same rows, nothing added
    assert await qty(client, headers, ing) == 4700

    wrong_sign = {"movements": [move(ing, "receipt", -300, 2)]}
    assert (
        await client.post("/v1/stock/movements", json=wrong_sign, headers=headers)
    ).status_code == 422


async def test_cross_tenant_movement_is_rejected(
    client: AsyncClient, make_tenant: MakeTenant
) -> None:
    a, b = auth_headers(await make_tenant()), auth_headers(await make_tenant())
    ing = await ingredient(client, a)
    batch = {"movements": [move(ing, "receipt", 100, 0)]}
    assert (await client.post("/v1/stock/movements", json=batch, headers=a)).status_code == 200
    # Same id from tenant B: invisible under RLS, so it's a conflict, not B's row.
    assert (await client.post("/v1/stock/movements", json=batch, headers=b)).status_code == 409
    # A new id for A's ingredient: the composite FK rejects it.
    fresh = {"movements": [move(ing, "receipt", 100, 0)]}
    assert (await client.post("/v1/stock/movements", json=fresh, headers=b)).status_code >= 400
    assert all(r["ingredient_id"] != ing for r in (await client.get("/v1/stock", headers=b)).json())


async def test_count_delta_is_against_on_hand_at_the_counts_time(
    client: AsyncClient, tenant: tuple[UUID, dict[str, str]]
) -> None:
    _, headers = tenant
    ing = await ingredient(client, headers)
    batch = {"movements": [move(ing, "receipt", 1000, 0), move(ing, "transfer", -200, 2)]}
    await client.post("/v1/stock/movements", json=batch, headers=headers)

    c = count(ing, 500, 3)
    resp = await client.post("/v1/stock/counts", json={"counts": [c]}, headers=headers)
    assert resp.status_code == 200, resp.text
    assert Decimal(resp.json()[0]["delta"]) == -300  # server had 800 at that time
    assert await qty(client, headers, ing) == 500

    # A retry gets the same answer, even though on hand is now 500.
    retry = await client.post("/v1/stock/counts", json={"counts": [c]}, headers=headers)
    assert retry.json() == resp.json()

    # Waste logged offline before the count syncs late: the count already saw its effect.
    late = {"movements": [move(ing, "transfer", -50, 2.5)]}
    await client.post("/v1/stock/movements", json=late, headers=headers)
    assert await qty(client, headers, ing) == 500

    # After the count, movements add up from the count.
    after = {"movements": [move(ing, "transfer", -100, 4)]}
    await client.post("/v1/stock/movements", json=after, headers=headers)
    level = await on_hand(client, headers, ing)
    assert Decimal(level["on_hand"]) == 400
    assert level["counted_at"].startswith("2026-11-20T18:00")

    # A count backdated to before the transfer compares against on hand back then (1000).
    early = await client.post(
        "/v1/stock/counts", json={"counts": [count(ing, 900, 1)]}, headers=headers
    )
    assert Decimal(early.json()[0]["delta"]) == -100
    assert await qty(client, headers, ing) == 400  # latest count still rules


async def test_low_stock_alert_fires_once_per_crossing(
    client: AsyncClient, tenant: tuple[UUID, dict[str, str]]
) -> None:
    tenant_id, headers = tenant
    ing = await ingredient(client, headers, par_level="3000", reorder_point="1000")

    async def post(*moves: dict[str, Any]) -> None:
        resp = await client.post(
            "/v1/stock/movements", json={"movements": list(moves)}, headers=headers
        )
        assert resp.status_code == 200, resp.text
        await drain("check_stock")

    async def low_alerts() -> list[str]:
        async with SessionLocal() as session, session.begin():
            await set_tenant(session, tenant_id)
            rows = await session.scalars(text("SELECT title FROM alerts WHERE kind = 'low_stock'"))
            return list(rows)

    await post(move(ing, "receipt", 2000, 0))
    assert await low_alerts() == []
    await post(move(ing, "transfer", -1500, 1))  # 500 < 1000: crossed
    await post(move(ing, "transfer", -100, 2))  # still below: no second alert
    alerts = await low_alerts()
    assert len(alerts) == 1 and alerts[0].endswith("low · reorder")
    assert (await on_hand(client, headers, ing))["status"] == "low"

    await post(move(ing, "receipt", 2000, 3))  # back above: re-armed
    await post(move(ing, "transfer", -2000, 4))  # below again: a new crossing
    assert len(await low_alerts()) == 2


async def test_sale_usage_follows_the_order(
    client: AsyncClient, tenant: tuple[UUID, dict[str, str]]
) -> None:
    tenant_id, headers = tenant
    ing = await ingredient(client, headers)
    gravy = (
        await client.post(
            "/v1/recipes",
            json={"name": "Gravy", "yield_qty": 1000, "yield_unit": "g"},
            headers=headers,
        )
    ).json()
    await client.put(
        f"/v1/recipes/{gravy['id']}/lines",
        json={"lines": [{"ingredient_id": ing, "qty": "600"}]},  # 0.6 g tomato per g gravy
        headers={**headers, "If-Match": '"1"'},
    )
    dish = (
        await client.post(
            "/v1/recipes",
            json={"name": "Dish", "yield_qty": 1, "yield_unit": "each"},
            headers=headers,
        )
    ).json()
    await client.put(
        f"/v1/recipes/{dish['id']}/lines",
        json={"lines": [{"sub_recipe_id": gravy["id"], "qty": "250"}]},
        headers={**headers, "If-Match": '"1"'},
    )
    await client.post(
        "/v1/menu-items",
        json={"name": "Butter Chicken", "price_cents": 1799, "recipe_id": dish["id"]},
        headers=headers,
    )
    await client.post("/v1/stock/counts", json={"counts": [count(ing, 1000, 0)]}, headers=headers)

    def order(status: str, qty: int) -> dict[str, Any]:
        return {
            "external_id": "X1",
            "channel": "dine_in",
            "placed_at": at(1),
            "status": status,
            "tax_cents": 0,
            "tip_cents": 0,
            "items": [
                {
                    "name": "Butter Chicken",
                    "quantity": str(qty),
                    "unit_price_cents": 1799,
                    "line_total_cents": 1799 * qty,
                }
            ],
        }

    async def ingest(payload: dict[str, Any]) -> None:
        async with SessionLocal() as session, session.begin():
            await set_tenant(session, tenant_id)
            await orders.ingest(session, "dineos", payload, None)
            await orders.project_pending(session)
        await drain("order_stock", "check_stock")

    await ingest(order("completed", 2))  # 2 x 250 g gravy x 0.6 = 300 g
    assert await qty(client, headers, ing) == 700
    await drain("order_stock")  # nothing left to do: retries converge
    await ingest(order("completed", 3))  # edited: one more plate
    assert await qty(client, headers, ing) == 550
    await ingest(order("cancelled", 3))  # cancelled: all of it comes back
    assert await qty(client, headers, ing) == 1000

    # Sold before it was on the menu: no usage until the owner adds it and replays.
    dal = {**order("completed", 1), "external_id": "X2"}
    dal["items"] = [{**dal["items"][0], "name": "Dal"}]
    await ingest(dal)
    assert await qty(client, headers, ing) == 1000
    await client.post(
        "/v1/menu-items",
        json={"name": "Dal", "price_cents": 999, "recipe_id": dish["id"]},
        headers=headers,
    )
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant_id)
        await orders.replay_orders(session, {})
    await drain("order_stock")
    assert await qty(client, headers, ing) == 850

    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant_id)
        usage = await inventory.stock_levels(session, [UUID(ing)])
    assert usage[0]["status"] == "ok"


def _blocks(plan: dict[str, Any]) -> int:
    """Shared buffers an EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) plan read, children included."""
    return int(plan.get("Shared Hit Blocks", 0)) + int(plan.get("Shared Read Blocks", 0))


async def test_stock_scan_is_bounded_by_the_last_count(
    client: AsyncClient, tenant: tuple[UUID, dict[str, str]]
) -> None:
    """Two years of sale usage before the last count must not be read again on every /stock.
    perf.md measured the unbounded scan at 1.1 s per call on a two-year copy; here the history
    is 50,000 movements and the read is held to a few index pages."""
    tenant_id, headers = tenant
    ing = await ingredient(client, headers)
    never_counted = await ingredient(client, headers)
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant_id)
        await session.execute(
            text(
                "INSERT INTO stock_movements (ingredient_id, kind, delta, occurred_at)"
                " SELECT :ing, 'sale_usage', -1,"
                " CAST(:t0 AS timestamptz) - make_interval(mins => g)"
                " FROM generate_series(1, 50000) g"
            ),
            {"ing": ing, "t0": T0},
        )
    await client.post("/v1/stock/counts", json={"counts": [count(ing, 700, 1)]}, headers=headers)
    batch = [move(ing, "transfer", -5, 2), move(never_counted, "receipt", 300, 2)]
    await client.post("/v1/stock/movements", json={"movements": batch}, headers=headers)
    owner = create_async_engine(MigrationSettings().migration_database_url)
    async with owner.begin() as conn:
        await conn.execute(text("ANALYZE stock_movements"))
    await owner.dispose()

    assert await qty(client, headers, ing) == 695  # the count plus what came after it
    assert await qty(client, headers, never_counted) == 300  # no count: every movement

    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant_id)
        explain = "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + inventory._LEVELS
        sql = explain + " WHERE i.id = ANY(:ids)"
        params = {"at": datetime.now(UTC), "ids": [UUID(ing)]}
        plan = (await session.execute(text(sql), params)).scalar_one()[0]["Plan"]
    assert _blocks(plan) < 100, plan  # the unbounded query read about 700 here
