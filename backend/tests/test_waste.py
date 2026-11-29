"""Waste log: idempotent entries that take stock away, cost at the price current when it
happened, a balanced waste expense in the ledger (booked once), and photo keys per tenant."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import text

from app import jobs
from app.db import SessionLocal, set_tenant
from tests.conftest import MakeTenant, auth_headers

pytestmark = pytest.mark.anyio
T0 = datetime(2026, 11, 20, 15, 0, tzinfo=UTC)


def at(hours: float) -> str:
    return (T0 + timedelta(hours=hours)).isoformat()


@pytest.fixture
async def tenant(make_tenant: MakeTenant) -> tuple[UUID, dict[str, str]]:
    tenant_id = await make_tenant()
    return tenant_id, auth_headers(tenant_id)


async def ingredient(client: AsyncClient, headers: dict[str, str]) -> str:
    body = {"name": f"Paneer {uuid.uuid4().hex[:6]}", "base_unit": "g"}
    resp = await client.post("/v1/ingredients", json=body, headers=headers)
    assert resp.status_code == 201, resp.text
    return str(resp.json()["id"])


def waste(ing: str, qty: int, hours: float, **extra: Any) -> dict[str, Any]:
    return {
        "id": str(uuid.uuid4()),
        "ingredient_id": ing,
        "quantity": str(qty),
        "reason": "spoiled",
        "occurred_at": at(hours),
        **extra,
    }


async def drain() -> None:
    while await jobs.run_once(["post_waste"]) is not None:
        pass


async def test_waste_takes_stock_and_books_its_cost_once(
    client: AsyncClient, tenant: tuple[UUID, dict[str, str]]
) -> None:
    tenant_id, headers = tenant
    ing = await ingredient(client, headers)
    for hours, cents in ((-1, 500), (5, 1000)):  # $5/kg, then $10/kg after the waste
        price = {"pack_qty": "1000", "pack_price_cents": cents, "observed_at": at(hours)}
        resp = await client.post(f"/v1/ingredients/{ing}/prices", json=price, headers=headers)
        assert resp.status_code == 201, resp.text
    receipt = {"id": str(uuid.uuid4()), "ingredient_id": ing, "kind": "receipt"}
    receipt |= {"delta": "2000", "occurred_at": at(0)}
    resp = await client.post("/v1/stock/movements", json={"movements": [receipt]}, headers=headers)
    assert resp.status_code == 200, resp.text

    batch = {"entries": [waste(ing, 300, 1)]}
    first = await client.post("/v1/waste", json=batch, headers=headers)
    assert first.status_code == 200, first.text
    again = await client.post("/v1/waste", json=batch, headers=headers)
    assert again.json() == first.json()  # an offline phone resent it: nothing added
    entry = first.json()[0]
    assert entry["cost_cents"] == 150  # 300 g at the $5/kg price current then, not $10/kg
    assert entry["photo_url"] is None

    stock = (await client.get("/v1/stock", headers=headers)).json()
    assert Decimal(next(s for s in stock if s["ingredient_id"] == ing)["on_hand"]) == 1700

    await drain()  # two jobs were queued (one per request); the second books nothing
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant_id)
        rows = await session.execute(
            text(
                "SELECT e.account, e.amount_cents, e.channel FROM ledger_entries e"
                " JOIN ledger_transactions t ON t.id = e.transaction_id"
                " WHERE t.kind = 'waste' ORDER BY e.account"
            )
        )
        assert [tuple(r) for r in rows] == [("inventory", -150, None), ("waste", 150, None)]

    report = await client.get(
        "/v1/reports/profit", params={"from": "2026-11-20", "to": "2026-11-20"}, headers=headers
    )
    assert report.status_code == 200, report.text
    assert report.json()["waste_cents"] == 150
    assert report.json()["daily"][0]["waste_cents"] == 150
    assert report.json()["channels"] == []  # waste belongs to no channel

    log = (await client.get("/v1/waste", headers=headers)).json()
    assert [w["id"] for w in log["items"]] == [entry["id"]]


async def test_waste_without_a_price_is_logged_but_not_booked(
    client: AsyncClient, tenant: tuple[UUID, dict[str, str]]
) -> None:
    tenant_id, headers = tenant
    ing = await ingredient(client, headers)
    resp = await client.post("/v1/waste", json={"entries": [waste(ing, 50, 0)]}, headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()[0]["cost_cents"] is None
    await drain()
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant_id)
        booked = await session.scalar(
            text("SELECT count(*) FROM ledger_transactions WHERE kind = 'waste'")
        )
    assert booked == 0  # no price: never guessed


async def test_reason_note_photo_and_paging(
    client: AsyncClient, tenant: tuple[UUID, dict[str, str]], make_tenant: MakeTenant
) -> None:
    tenant_id, headers = tenant
    ing = await ingredient(client, headers)

    no_note = {"entries": [waste(ing, 10, 0, reason="other")]}
    assert (await client.post("/v1/waste", json=no_note, headers=headers)).status_code == 422
    stock_waste = {"id": str(uuid.uuid4()), "ingredient_id": ing, "kind": "waste"}
    stock_waste |= {"delta": "-10", "occurred_at": at(0)}
    resp = await client.post(
        "/v1/stock/movements", json={"movements": [stock_waste]}, headers=headers
    )
    assert resp.status_code == 422  # waste needs a reason, so it only goes through /v1/waste

    other = await make_tenant()
    theirs = (
        await client.post(
            "/v1/waste/upload-url", json={"content_type": "image/jpeg"}, headers=auth_headers(other)
        )
    ).json()["object_key"]
    stolen = {"entries": [waste(ing, 10, 0, photo_key=theirs)]}
    assert (await client.post("/v1/waste", json=stolen, headers=headers)).status_code == 422

    upload = await client.post(
        "/v1/waste/upload-url", json={"content_type": "image/png"}, headers=headers
    )
    key = upload.json()["object_key"]
    assert key.startswith(f"{tenant_id}/") and key.endswith(".png")
    with_photo = waste(ing, 20, 1, photo_key=key, reason="other", note="tray fell")
    older = waste(ing, 5, 0, reason="dropped")
    for e in (older, with_photo):
        resp = await client.post("/v1/waste", json={"entries": [e]}, headers=headers)
        assert resp.status_code == 200, resp.text

    page = (await client.get("/v1/waste", params={"limit": 1}, headers=headers)).json()
    assert [w["id"] for w in page["items"]] == [with_photo["id"]]  # latest occurred_at first
    assert key in page["items"][0]["photo_url"]
    assert page["items"][0]["note"] == "tray fell"
    rest = (
        await client.get(
            "/v1/waste", params={"limit": 1, "cursor": page["next_cursor"]}, headers=headers
        )
    ).json()
    assert [w["id"] for w in rest["items"]] == [older["id"]]
    assert rest["next_cursor"] is None
