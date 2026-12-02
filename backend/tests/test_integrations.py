"""Uber Eats: signed webhooks, dedup, sync from the platform's current state, accept, cancel."""

import hashlib
import hmac
import json
from typing import Any
from urllib.parse import parse_qs, urlparse
from uuid import UUID

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app import jobs
from app.config import MigrationSettings, settings
from app.db import SessionLocal, set_tenant
from app.integrations import cli, service, uber_eats
from app.orders import service as orders
from tests.conftest import MakeTenant, auth_headers

pytestmark = pytest.mark.anyio
SECRET = "test-uber-client-secret"
URL = "/v1/webhooks/uber-eats"


def usd(cents: int) -> dict[str, Any]:
    return {"amount": cents, "currency_code": "USD"}


def order(state: str = "CREATED", order_id: str = "ue-1") -> dict[str, Any]:
    """Shape of GET /v2/eats/order/{id}, trimmed to the fields we read."""
    return {
        "id": order_id,
        "current_state": state,
        "placed_at": "2026-11-20T19:05:00-05:00",
        "cart": {
            "items": [
                {
                    "title": "Butter Chicken",
                    "quantity": 2,
                    "price": {"unit_price": usd(1799), "total_price": usd(3598)},
                },
                {"title": "Garlic Naan", "quantity": 1, "price": {"unit_price": usd(399)}},
            ]
        },
        "payment": {"charges": {"tax": usd(315), "tip": usd(500)}},
    }


def test_maps_an_uber_order_to_the_inbox_payload() -> None:
    payload = service.to_order_payload(order())
    assert payload == {
        "external_id": "ue-1",
        "channel": "ubereats",
        "placed_at": "2026-11-21T00:05:00+00:00",  # stored in UTC
        "tax_cents": 315,
        "tip_cents": 500,
        "items": [
            {
                "name": "Butter Chicken",
                "quantity": "2",
                "unit_price_cents": 1799,
                "line_total_cents": 3598,
            },
            {
                "name": "Garlic Naan",
                "quantity": "1",
                "unit_price_cents": 399,
                "line_total_cents": 399,
            },
        ],
    }
    assert "status" not in payload  # absent = completed, same hash rule as CSV orders
    assert service.to_order_payload(order("CANCELED"))["status"] == "cancelled"
    assert service.to_order_payload(order("DENIED"))["status"] == "cancelled"


def test_signature_is_hmac_sha256_hex_of_the_raw_body() -> None:
    body = b'{"a":1}'
    good = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    assert uber_eats.verify_signature(body, good, SECRET)
    assert uber_eats.verify_signature(body, good.upper(), SECRET)  # header case doesn't matter
    assert not uber_eats.verify_signature(body + b" ", good, SECRET)
    assert not uber_eats.verify_signature(body, None, SECRET)
    assert not uber_eats.verify_signature(body, "é" * 64, SECRET)  # junk header: 401, not a 500


def webhook(
    event_type: str, event_id: str, store: str = "store-1", order_id: str = "ue-1"
) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(
        {
            "event_type": event_type,
            "event_id": event_id,
            "event_time": 1763683500,
            "meta": {"resource_id": order_id, "user_id": store, "status": "pos"},
            "resource_href": f"https://api.uber.com/v2/eats/order/{order_id}",
        }
    ).encode()
    sig = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return body, {"X-Uber-Signature": sig, "Content-Type": "application/json"}


class FakeUber:
    """Stands in for Uber: holds each order's current state and records accepts, and plays
    the store sign-in (each code belongs to a merchant user who manages some stores)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.orders: dict[str, dict[str, Any]] = {}
        self.accepted: list[str] = []
        self.merchants: dict[str, list[str]] = {}  # code -> store ids that user manages
        self.activated: list[str] = []
        monkeypatch.setattr(settings, "uber_eats_client_id", "test-client")
        monkeypatch.setattr(settings, "uber_eats_client_secret", SECRET)
        monkeypatch.setattr(uber_eats, "get_order", self.get_order)
        monkeypatch.setattr(uber_eats, "accept_order", self.accept_order)
        monkeypatch.setattr(uber_eats, "exchange_code", self.exchange_code)
        monkeypatch.setattr(uber_eats, "merchant_stores", self.merchant_stores)
        monkeypatch.setattr(uber_eats, "activate_store", self.activate_store)

    async def exchange_code(self, code: str, redirect_uri: str) -> str:
        assert redirect_uri.endswith("/settings/integrations/uber-callback")
        if code not in self.merchants:
            raise httpx.HTTPStatusError("bad code", request=REQ, response=httpx.Response(400))
        return f"token-for-{code}"

    async def merchant_stores(self, token: str) -> list[str]:
        return self.merchants[token.removeprefix("token-for-")]

    async def activate_store(self, token: str, store_id: str, partner_store_id: str) -> None:
        self.activated.append(store_id)

    async def get_order(self, order_id: str) -> dict[str, Any]:
        return self.orders[order_id]

    async def accept_order(self, order_id: str) -> None:
        self.accepted.append(order_id)
        self.orders[order_id] = {**self.orders[order_id], "current_state": "ACCEPTED"}


@pytest.fixture
def uber(monkeypatch: pytest.MonkeyPatch) -> FakeUber:
    return FakeUber(monkeypatch)


REQ = httpx.Request("POST", "https://auth.uber.example/token")


async def sign_in_to_uber(
    client: AsyncClient, uber: FakeUber, headers: dict[str, str], stores: list[str]
) -> httpx.Response:
    """The whole store sign-in: authorize, the merchant signs in at Uber, complete."""
    start = await client.post("/v1/integrations/uber-eats/authorize", headers=headers)
    assert start.status_code == 200, start.text
    state = parse_qs(urlparse(start.json()["authorize_url"]).query)["state"][0]
    code = f"code-{len(uber.merchants)}"
    uber.merchants[code] = stores
    return await client.post(
        "/v1/integrations/uber-eats/complete",
        json={"code": code, "state": state},
        headers=headers,
    )


@pytest.fixture
async def store(client: AsyncClient, uber: FakeUber, make_tenant: MakeTenant) -> UUID:
    tenant_id = await make_tenant()
    resp = await sign_in_to_uber(client, uber, auth_headers(tenant_id), ["store-1"])
    assert resp.json() == {"connected": ["store-1"], "taken": []}, resp.text
    return tenant_id


async def drain() -> None:
    """Sync jobs, then the projection (in-process, as the Celery task would), then postings."""
    while await jobs.run_once(["sync_uber_eats_order"]) is not None:
        pass
    owner = create_async_engine(MigrationSettings().migration_database_url)
    async with owner.connect() as conn:
        tenants = list(await conn.scalars(text("SELECT DISTINCT tenant_id FROM order_outbox")))
    await owner.dispose()
    for tenant_id in tenants:
        async with SessionLocal() as session, session.begin():
            await set_tenant(session, tenant_id)
            await orders.project_pending(session)
    while await jobs.run_once(["post_order"]) is not None:
        pass


async def tenant_rows(tenant_id: UUID, sql: str) -> list[Any]:
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant_id)
        return list(await session.execute(text(sql)))


async def test_rejects_a_bad_signature(client: AsyncClient, uber: FakeUber, store: UUID) -> None:
    body, headers = webhook("orders.notification", "ev-1")
    resp = await client.post(URL, content=body, headers={**headers, "X-Uber-Signature": "00" * 32})
    assert resp.status_code == 401
    assert await tenant_rows(store, "SELECT 1 FROM webhook_deliveries") == []


async def test_new_order_is_recorded_posted_and_accepted_once(
    client: AsyncClient, uber: FakeUber, store: UUID
) -> None:
    uber.orders["ue-1"] = order()
    body, headers = webhook("orders.notification", "ev-1")
    for _ in range(3):  # Uber retries until it sees a 200: one delivery, one job
        assert (await client.post(URL, content=body, headers=headers)).status_code == 200
    assert (
        len(await tenant_rows(store, "SELECT 1 FROM jobs WHERE kind = 'sync_uber_eats_order'")) == 1
    )
    await drain()

    rows = await tenant_rows(store, "SELECT source, channel, status, total_cents FROM orders")
    assert [tuple(r) for r in rows] == [("uber_eats", "ubereats", "completed", 3997 + 315 + 500)]
    assert uber.accepted == ["ue-1"]
    kinds = await tenant_rows(store, "SELECT kind FROM ledger_transactions ORDER BY id")
    assert [k for (k,) in kinds] == ["sale"]

    # A late, duplicate-looking notification with a new event id: synced again, not re-accepted.
    body, headers = webhook("orders.notification", "ev-2")
    await client.post(URL, content=body, headers=headers)
    await drain()
    assert uber.accepted == ["ue-1"]
    assert len(await tenant_rows(store, "SELECT 1 FROM orders")) == 1


async def test_cancel_reverses_the_sale_even_if_an_old_webhook_arrives_last(
    client: AsyncClient, uber: FakeUber, store: UUID
) -> None:
    uber.orders["ue-1"] = order()
    await client.post(
        URL,
        content=webhook("orders.notification", "ev-1")[0],
        headers=webhook("orders.notification", "ev-1")[1],
    )
    await drain()

    uber.orders["ue-1"] = order("CANCELED")
    for event_type, event_id in (("orders.cancel", "ev-3"), ("orders.notification", "ev-2")):
        body, headers = webhook(event_type, event_id)  # ev-2 is older but delivered last
        await client.post(URL, content=body, headers=headers)
    await drain()

    rows = await tenant_rows(store, "SELECT status FROM orders")
    assert [s for (s,) in rows] == ["cancelled"]  # the stale webhook didn't resurrect it
    kinds = await tenant_rows(store, "SELECT kind FROM ledger_transactions ORDER BY id")
    assert [k for (k,) in kinds] == ["sale", "reversal"]
    total = await tenant_rows(store, "SELECT coalesce(sum(amount_cents), 0) FROM ledger_entries")
    assert total[0][0] == 0
    assert uber.accepted == ["ue-1"]
    # Nothing was sold: its dishes (not on this menu) aren't flagged as unmatched sales either.
    resp = await client.get(
        "/v1/orders/unmatched",
        params={"since": "2026-11-01T00:00:00Z"},
        headers=auth_headers(store),
    )
    assert resp.json()["items"] == []


async def test_unknown_store_and_other_events_are_acknowledged_and_ignored(
    client: AsyncClient, uber: FakeUber, store: UUID
) -> None:
    body, headers = webhook("orders.notification", "ev-9", store="someone-else")
    assert (await client.post(URL, content=body, headers=headers)).status_code == 200
    body, headers = webhook("store.status.changed", "ev-10")
    assert (await client.post(URL, content=body, headers=headers)).status_code == 200
    assert await tenant_rows(store, "SELECT 1 FROM webhook_deliveries") == []


async def test_typing_a_store_id_proves_nothing(
    client: AsyncClient, uber: FakeUber, make_tenant: MakeTenant
) -> None:
    """The squatting attack: claiming someone else's Uber store by its id is refused."""
    resp = await client.post(
        "/v1/integrations",
        json={"provider": "uber_eats", "external_store_id": "store-1"},
        headers=auth_headers(await make_tenant()),
    )
    assert resp.status_code == 422


async def test_uber_sign_in_claims_only_the_stores_that_merchant_manages(
    client: AsyncClient, uber: FakeUber, make_tenant: MakeTenant, store: UUID
) -> None:
    other = auth_headers(await make_tenant())
    # store-1 was proven first by `store`; store-2 is new.
    resp = await sign_in_to_uber(client, uber, other, ["store-1", "store-2"])
    assert resp.json() == {"connected": ["store-2"], "taken": ["store-1"]}
    assert uber.activated == ["store-1", "store-2"]  # each activated once, by its owner
    listed = (await client.get("/v1/integrations", headers=other)).json()["items"]
    assert [(i["external_store_id"], i["status"]) for i in listed] == [("store-2", "verified")]
    again = await sign_in_to_uber(client, uber, other, ["store-2"])  # idempotent
    assert again.json() == {"connected": ["store-2"], "taken": []}


async def test_sign_in_must_finish_where_it_started(
    client: AsyncClient, uber: FakeUber, make_tenant: MakeTenant
) -> None:
    """OAuth login CSRF: a state from someone else's session (or a forged one) is refused."""
    mine, theirs = auth_headers(await make_tenant()), auth_headers(await make_tenant())
    start = await client.post("/v1/integrations/uber-eats/authorize", headers=theirs)
    state = parse_qs(urlparse(start.json()["authorize_url"]).query)["state"][0]
    uber.merchants["victim-code"] = ["victim-store"]
    complete = "/v1/integrations/uber-eats/complete"
    body = {"code": "victim-code", "state": state}
    assert (await client.post(complete, json=body, headers=mine)).status_code == 403
    body["state"] = state[:-2] + "xx"
    assert (await client.post(complete, json=body, headers=theirs)).status_code == 400
    # A code Uber rejects saves nothing.
    body = {"code": "unknown", "state": state}
    assert (await client.post(complete, json=body, headers=theirs)).status_code == 502
    assert (await client.get("/v1/integrations", headers=theirs)).json()["items"] == []


async def test_pending_doordash_claim_routes_nothing_and_blocks_no_one(
    client: AsyncClient, make_tenant: MakeTenant
) -> None:
    squatter, owner = await make_tenant(), await make_tenant()
    body = {"provider": "doordash", "external_store_id": "dd-9"}
    first = await client.post("/v1/integrations", json=body, headers=auth_headers(squatter))
    assert first.status_code == 201 and first.json()["status"] == "pending"
    assert first.json()["expires_at"] is not None
    mine = await client.post("/v1/integrations", json=body, headers=auth_headers(owner))
    assert mine.status_code == 201 and mine.json()["status"] == "pending"  # not blocked
    async with SessionLocal() as session, session.begin():
        assert await service._verified_owner(session, "doordash", "dd-9") is None  # no routing
    # The operator confirms the real owner; the squatter's claim stays pending, routes nothing.
    assert await cli.verify(UUID(mine.json()["id"])) == "Verified store dd-9."
    assert await cli.verify(UUID(first.json()["id"])) == (
        "Another restaurant already has this store verified; nothing changed."
    )
    async with SessionLocal() as session, session.begin():
        assert await service._verified_owner(session, "doordash", "dd-9") == owner
    again = await client.post("/v1/integrations", json=body, headers=auth_headers(squatter))
    assert again.status_code == 409


async def test_an_expired_pending_claim_disappears(
    client: AsyncClient, make_tenant: MakeTenant
) -> None:
    headers = auth_headers(await make_tenant())
    body = {"provider": "doordash", "external_store_id": "dd-old"}
    claim = (await client.post("/v1/integrations", json=body, headers=headers)).json()
    owner = create_async_engine(MigrationSettings().migration_database_url)
    async with owner.begin() as conn:
        await conn.execute(
            text("UPDATE integrations SET expires_at = now() - interval '1 minute' WHERE id = :i"),
            {"i": claim["id"]},
        )
    await owner.dispose()
    assert (await client.get("/v1/integrations", headers=headers)).json()["items"] == []
    fresh = await client.post("/v1/integrations", json=body, headers=headers)
    assert fresh.status_code == 201 and fresh.json()["id"] != claim["id"]
