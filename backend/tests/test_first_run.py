"""First-run checklist progress, channel fee reposts, and what happens when two people set up the
same restaurant at once (duplicate names, counts, rebuilds)."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import text

from app.db import SessionLocal, set_tenant
from app.ledger import service as ledger
from app.orders import service as orders
from tests.conftest import MakeTenant, auth_headers
from tests.test_ledger import order_payload
from tests.test_onboarding import bearer, email, invite, signup

pytestmark = pytest.mark.anyio


async def test_progress_is_derived_and_only_dismissal_is_stored(
    client: AsyncClient, created_tenants: list[UUID]
) -> None:
    owner = await signup(client, created_tenants, email())
    h = bearer(owner)

    async def progress() -> dict[str, Any]:
        resp = await client.get("/v1/onboarding", headers=h)
        assert resp.status_code == 200
        body: dict[str, Any] = resp.json()
        return body

    first = await progress()
    assert [s["key"] for s in first["steps"]] == [
        "basics", "sales", "menu", "costed", "receipts", "team", "count",
    ]  # fmt: skip
    assert first["done"] == 0 and first["costed_share"] is None and not first["dismissed"]

    etag = (await client.get("/v1/restaurant", headers=h)).headers["etag"]
    await client.patch("/v1/restaurant", json={"currency": "USD"}, headers={**h, "If-Match": etag})
    await invite(client, h, email())
    done = {s["key"] for s in (await progress())["steps"] if s["done"]}
    assert done == {"basics", "team"}

    assert (await client.post("/v1/onboarding/dismiss", headers=h)).status_code == 204
    assert (await progress())["dismissed"] is True


async def _ingest_and_post(tenant: UUID, payload: dict[str, Any]) -> UUID:
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant)
        await orders.ingest(session, "dineos", payload, None)
        await orders.project_pending(session)
        order_id: UUID = await session.scalar(
            text("SELECT id FROM orders WHERE external_id = :e"), {"e": payload["external_id"]}
        )
        await ledger.post_order(session, {"order_id": str(order_id)})
        return order_id


async def _run_reposts(tenant: UUID) -> None:
    """Run the queued repost jobs in-process, twice (jobs must be safe to run twice)."""
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant)
        payloads = list(
            await session.scalars(
                text("SELECT payload FROM jobs WHERE kind = 'repost_channel_fee' ORDER BY id")
            )
        )
        for payload in payloads * 2:
            await ledger.repost_channel_fee(session, payload)


async def test_setting_a_fee_reposts_past_sales_and_missing_fees_are_flagged(
    client: AsyncClient, make_tenant: MakeTenant
) -> None:
    tenant = await make_tenant()
    h = auth_headers(tenant)
    sale = order_payload("u1", "ubereats", [("Naan", 2, 1000)], 0, 0)
    sold = datetime.now(UTC) - timedelta(days=1)  # inside the checklist's 28-day window
    sale["placed_at"] = sold.isoformat()
    await _ingest_and_post(tenant, sale)
    days = f"from={(sold - timedelta(days=1)).date()}&to={(sold + timedelta(days=1)).date()}"
    report = (await client.get(f"/v1/reports/profit?{days}", headers=h)).json()
    assert report["channels_missing_fee"] == ["ubereats"]  # no fee: commission counted as 0
    assert report["channels"][0]["commission_cents"] == 0
    first = (await client.get("/v1/onboarding", headers=h)).json()
    assert first["channels_missing_fee"] == ["ubereats"]
    assert first["unmatched_items"] == 1  # "Naan" is on no menu yet

    fee = {"commission_bps": 3000, "fixed_fee_cents": 0}
    await client.put("/v1/channel-fees/ubereats", json=fee, headers=h)
    await client.put("/v1/channel-fees/ubereats", json=fee, headers=h)  # same again: no new job
    await _run_reposts(tenant)
    report = (await client.get(f"/v1/reports/profit?{days}", headers=h)).json()
    assert report["channels_missing_fee"] == []
    channel = report["channels"][0]
    assert (channel["revenue_cents"], channel["commission_cents"]) == (1000, 300)

    # A fee change later reposts once more; the books still balance (the DB checks that).
    await client.put("/v1/channel-fees/ubereats", json={"commission_bps": 2000}, headers=h)
    await _run_reposts(tenant)
    report = (await client.get(f"/v1/reports/profit?{days}", headers=h)).json()
    assert report["channels"][0]["commission_cents"] == 200
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant)
        jobs = await session.scalar(
            text("SELECT count(*) FROM jobs WHERE kind = 'repost_channel_fee'")
        )
        live = await session.scalar(
            text(
                "SELECT count(*) FROM ledger_transactions s WHERE s.kind = 'sale' AND NOT EXISTS"
                " (SELECT 1 FROM ledger_transactions r WHERE r.reverses_id = s.id)"
            )
        )
    assert (jobs, live) == (2, 1)  # one job per real change, one sale still in the books


async def test_duplicate_name_409_returns_the_existing_id(
    client: AsyncClient, make_tenant: MakeTenant
) -> None:
    h = auth_headers(await make_tenant())
    made = await asyncio.gather(
        *(client.post("/v1/ingredients", json={"name": n, "base_unit": "g"}, headers=h)
          for n in ("Onions", "onions"))
    )  # fmt: skip
    codes = sorted(r.status_code for r in made)
    assert codes == [201, 409]
    winner = next(r for r in made if r.status_code == 201).json()["id"]
    loser = next(r for r in made if r.status_code == 409).json()
    assert loser["existing_id"] == winner


async def test_two_people_counting_one_item_dont_double_it(
    client: AsyncClient, make_tenant: MakeTenant
) -> None:
    h = auth_headers(await make_tenant())
    rice = (
        await client.post("/v1/ingredients", json={"name": "Rice", "base_unit": "g"}, headers=h)
    ).json()

    def count(qty: int) -> Any:
        return client.post(
            "/v1/stock/counts",
            json={
                "counts": [
                    {
                        "id": str(uuid.uuid4()),
                        "ingredient_id": rice["id"],
                        "counted_qty": str(qty),
                        "counted_at": "2026-12-01T22:00:00Z",
                    }
                ]
            },
            headers=h,
        )

    for _ in range(3):  # races are timing-dependent: try a few times
        results = await asyncio.gather(count(5000), count(5000))
        assert all(r.status_code < 300 for r in results), results[0].text
        stock = (await client.get("/v1/stock", headers=h)).json()
        row = next(i for i in stock if i["ingredient_id"] == rice["id"])
        assert Decimal(row["on_hand"]) == 5000


async def test_two_counts_of_one_item_in_one_batch_chain(
    client: AsyncClient, make_tenant: MakeTenant
) -> None:
    h = auth_headers(await make_tenant())
    oil = (
        await client.post("/v1/ingredients", json={"name": "Oil", "base_unit": "ml"}, headers=h)
    ).json()
    counts = [
        {"id": str(uuid.uuid4()), "ingredient_id": oil["id"], "counted_qty": q, "counted_at": t}
        for q, t in (("6", "2026-12-01T22:00:00Z"), ("8", "2026-12-01T21:00:00Z"))
    ]
    resp = await client.post("/v1/stock/counts", json={"counts": counts}, headers=h)
    assert resp.status_code < 300, resp.text
    stock = (await client.get("/v1/stock", headers=h)).json()
    assert Decimal(next(i for i in stock if i["ingredient_id"] == oil["id"])["on_hand"]) == 6


async def test_rebuild_orders_twice_in_a_minute_runs_once(
    client: AsyncClient, make_tenant: MakeTenant
) -> None:
    h = auth_headers(await make_tenant())
    first, second = await asyncio.gather(
        client.post("/v1/orders/replay", headers=h), client.post("/v1/orders/replay", headers=h)
    )
    ids = sorted([first.json()["job_id"], second.json()["job_id"]], key=lambda j: j is None)
    assert ids[0] is not None and ids[1] is None
