"""Order ingestion: dedup rules, the outbox -> Celery path, pickup and DoorDash webhooks."""

import hashlib
import hmac
import json
import time
from collections.abc import Iterator
from typing import Any
from uuid import UUID

import pytest
import redis
from celery import Celery
from celery.contrib.testing.worker import start_worker
from httpx import AsyncClient
from kombu.exceptions import OperationalError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import MigrationSettings, settings
from app.db import SessionLocal, set_tenant
from app.integrations import cli
from app.orders import service, tasks
from tests.conftest import MakeTenant, auth_headers

pytestmark = pytest.mark.anyio


def payload(tip: int, external_id: str = "1001") -> dict[str, Any]:
    return {
        "external_id": external_id,
        "channel": "dine_in",
        "placed_at": "2026-11-20T19:00:00+00:00",
        "tax_cents": 100,
        "tip_cents": tip,
        "items": [
            {"name": "Dal", "quantity": "1", "unit_price_cents": 1000, "line_total_cents": 1000}
        ],
    }


async def ingest(tenant_id: UUID, body: dict[str, Any], sequence: int | None = None) -> str:
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant_id)
        return await service.ingest(session, "dineos", body, None, sequence)


async def project_pending(tenant_id: UUID) -> None:
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant_id)
        await service.project_pending(session)


async def scalar(sql: str, **params: Any) -> Any:
    """As the owner role: sees every tenant's rows (outbox, events)."""
    owner = create_async_engine(MigrationSettings().migration_database_url)
    async with owner.connect() as conn:
        value = await conn.scalar(text(sql), params)
    await owner.dispose()
    return value


async def tip_of(tenant_id: UUID, external_id: str = "1001") -> Any:
    return await scalar(
        "SELECT tip_cents FROM orders WHERE tenant_id = :t AND external_id = :e",
        t=tenant_id,
        e=external_id,
    )


async def test_a_change_back_to_earlier_content_is_a_new_version(make_tenant: MakeTenant) -> None:
    """Regression: dedup by content alone dropped A -> B -> A, so the order stuck at B."""
    tenant = await make_tenant()
    assert await ingest(tenant, payload(600)) == "new"
    assert await ingest(tenant, payload(600)) == "duplicate"  # re-import / redelivery
    assert await ingest(tenant, payload(800)) == "updated"
    assert await ingest(tenant, payload(600)) == "updated"  # back to A: kept
    await project_pending(tenant)
    assert await tip_of(tenant) == 600
    assert await scalar("SELECT count(*) FROM order_events WHERE tenant_id = :t", t=tenant) == 3


async def test_sequence_drops_late_and_repeated_versions(make_tenant: MakeTenant) -> None:
    tenant = await make_tenant()
    assert await ingest(tenant, payload(600), sequence=1) == "new"
    assert await ingest(tenant, payload(800), sequence=3) == "updated"
    assert await ingest(tenant, payload(700), sequence=2) == "stale"  # arrived late
    assert await ingest(tenant, payload(800), sequence=3) == "duplicate"
    await project_pending(tenant)
    assert await tip_of(tenant) == 800


async def test_unchanged_content_still_raises_the_sequence(make_tenant: MakeTenant) -> None:
    """v1 = A, v3 = A (no change), then v2 = B arrives late: B is older than v3, so stale."""
    tenant = await make_tenant()
    assert await ingest(tenant, payload(600), sequence=1) == "new"
    assert await ingest(tenant, payload(600), sequence=3) == "duplicate"
    assert await ingest(tenant, payload(800), sequence=2) == "stale"
    await project_pending(tenant)
    assert await tip_of(tenant) == 600


async def test_replay_never_moves_an_order_backwards(make_tenant: MakeTenant) -> None:
    """A replay that read an older event before a live projection applied a newer one."""
    tenant = await make_tenant()
    await ingest(tenant, payload(600))
    await ingest(tenant, payload(800))
    await project_pending(tenant)
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant)
        oldest = (
            await session.execute(text("SELECT id, payload FROM order_events ORDER BY id LIMIT 1"))
        ).one()
        result = await service.project(
            session, "dineos", dict(oldest.payload), oldest.id, {}, force=True
        )
    assert result == "stale"
    assert await tip_of(tenant) == 800


async def test_broker_down_keeps_the_outbox(
    make_tenant: MakeTenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = await make_tenant()
    await ingest(tenant, payload(600))
    event = await scalar("SELECT event_id FROM order_outbox WHERE tenant_id = :t", t=tenant)
    # A real Celery client pointed at a port nothing listens on: publishing fails for real.
    # (Celery prefers the CELERY_BROKER_URL env var over its broker argument.)
    monkeypatch.delenv("CELERY_BROKER_URL", raising=False)
    dead = Celery("dead", broker="redis://127.0.0.1:1/0")
    dead.conf.broker_connection_timeout = 1
    monkeypatch.setattr(tasks, "celery", dead)
    with pytest.raises(OperationalError):
        await tasks.relay_once()
    assert await scalar("SELECT count(*) FROM order_outbox WHERE event_id = :e", e=event) == 1


@pytest.fixture
def celery_worker() -> Iterator[None]:
    """A real Celery worker (solo pool, in a thread) on the real Redis broker. Not eager mode:
    eager skips the broker, JSON serialization and acks, which are what this has to prove,
    and can't run the task's own event loop inside the test's running loop."""
    with start_worker(tasks.celery, pool="solo", perform_ping_check=False, loglevel="WARNING"):
        yield


def wait_for(feed: Any, external_id: str, timeout: float = 20) -> dict[str, Any]:
    """Next feed message for this order (other tests' leftovers may share the queue)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        message = feed.get_message(timeout=0.2)
        if message and message["type"] == "message":
            change: dict[str, Any] = json.loads(message["data"])
            if change["order"]["external_id"] == external_id:
                return change
    raise AssertionError(f"no feed message for {external_id}")


async def test_outbox_relays_through_celery_and_replays_are_harmless(
    make_tenant: MakeTenant, celery_worker: None
) -> None:
    tenant = await make_tenant()
    feed = redis.Redis.from_url(settings.redis_url).pubsub()  # type: ignore[no-untyped-call]
    feed.subscribe(tasks.feed_channel(tenant))

    await ingest(tenant, payload(600))
    event = await scalar("SELECT event_id FROM order_outbox WHERE tenant_id = :t", t=tenant)
    while await tasks.relay_once():  # publish everything queued, then the outbox is empty
        pass
    assert await scalar("SELECT count(*) FROM order_outbox WHERE tenant_id = :t", t=tenant) == 0
    first = wait_for(feed, "1001")
    assert (first["result"], first["order"]["tip_cents"]) == ("new", 600)

    # The same message delivered twice more (relay crashed before its commit, broker
    # redelivery): projecting it again changes nothing and publishes nothing.
    for _ in range(2):
        tasks.celery.send_task("orders.project_event", (str(tenant), str(event)))
    await ingest(tenant, payload(800))
    while await tasks.relay_once():
        pass
    second = wait_for(feed, "1001")  # FIFO, one worker: the replays ran before this
    assert (second["result"], second["order"]["tip_cents"]) == ("updated", 800)
    assert second["order"]["id"] == first["order"]["id"]

    assert await scalar("SELECT count(*) FROM orders WHERE tenant_id = :t", t=tenant) == 1
    assert await scalar("SELECT count(*) FROM order_items WHERE tenant_id = :t", t=tenant) == 1
    posts = "SELECT count(*) FROM jobs WHERE tenant_id = :t AND kind = 'post_order'"
    assert await scalar(posts, t=tenant) == 2  # one ledger posting per version, not per delivery
    feed.close()


def sign(body: bytes, secret: str) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def pickup_order(version: int, status: str = "completed") -> bytes:
    return json.dumps(
        {
            "order_id": "web-1042",
            "version": version,
            "placed_at": "2026-11-29T18:05:00-05:00",
            "status": status,
            "tax_cents": 120,
            "tip_cents": 200,
            "items": [{"name": "Butter Chicken", "quantity": 2, "unit_price_cents": 1799}],
        }
    ).encode()


async def test_pickup_webhook_is_signed_versioned_and_tenant_scoped(
    client: AsyncClient, make_tenant: MakeTenant
) -> None:
    tenant, other = await make_tenant(), await make_tenant()
    url = f"/v1/webhooks/pickup/{tenant}"
    assert (
        await client.post(url, content=pickup_order(1))
    ).status_code == 401  # not connected: same answer as a bad signature

    connected = await client.post(
        "/v1/integrations", json={"provider": "pickup"}, headers=auth_headers(tenant)
    )
    assert connected.status_code == 201, connected.text
    secret = connected.json()["secret"]
    again = await client.post(
        "/v1/integrations", json={"provider": "pickup"}, headers=auth_headers(tenant)
    )
    assert again.json()["secret"] is None  # idempotent, and the secret is shown only once

    async def post(body: bytes, signature: str | None = None, to: str = url) -> Any:
        headers = {"X-DineOS-Signature": signature or sign(body, secret)}
        return await client.post(to, content=body, headers=headers)

    assert (await post(pickup_order(1), signature="0" * 64)).status_code == 401
    assert (await client.post(url, content=pickup_order(1))).status_code == 401  # unsigned
    # Another restaurant's URL with this restaurant's secret: not connected there.
    assert (await post(pickup_order(1), to=f"/v1/webhooks/pickup/{other}")).status_code == 401
    bad = b'{"order_id": "x", "version": 0}'
    assert (await post(bad)).status_code == 422

    assert (await post(pickup_order(1))).json() == {"result": "new"}
    assert (await post(pickup_order(1))).json() == {"result": "duplicate"}
    assert (await post(pickup_order(3, "cancelled"))).json() == {"result": "updated"}
    assert (await post(pickup_order(2))).json() == {"result": "stale"}  # late redelivery
    await project_pending(tenant)
    order = await scalar(
        "SELECT row_to_json(o) FROM orders o WHERE tenant_id = :t AND external_id = 'web-1042'",
        t=tenant,
    )
    assert (order["channel"], order["status"], order["total_cents"]) == (
        "pickup",
        "cancelled",
        2 * 1799 + 120 + 200,
    )
    assert order["placed_at"].startswith("2026-11-29T23:05:00")  # stored in UTC


async def test_pickup_secret_is_shown_once_and_rotating_replaces_it(
    client: AsyncClient, make_tenant: MakeTenant
) -> None:
    tenant, other = await make_tenant(), await make_tenant()
    owner = auth_headers(tenant)
    connected = (
        await client.post("/v1/integrations", json={"provider": "pickup"}, headers=owner)
    ).json()
    old = connected["secret"]
    assert old  # returned when made
    # ... and never again: not on a repeat connect, not in the list.
    again = await client.post("/v1/integrations", json={"provider": "pickup"}, headers=owner)
    assert again.json()["secret"] is None
    listed = (await client.get("/v1/integrations", headers=owner)).json()
    assert [i["secret"] for i in listed["items"]] == [None]
    assert listed["webhook_base_url"] == settings.public_api_url.rstrip("/")

    rotated = await client.post(f"/v1/integrations/{connected['id']}/rotate-secret", headers=owner)
    new = rotated.json()["secret"]
    assert rotated.status_code == 200 and new and new != old
    assert (await client.get("/v1/integrations", headers=owner)).json()["items"][0][
        "secret"
    ] is None

    url = f"/v1/webhooks/pickup/{tenant}"
    body = pickup_order(1)
    stale = await client.post(url, content=body, headers={"X-DineOS-Signature": sign(body, old)})
    assert stale.status_code == 401  # the old secret stopped working
    ok = await client.post(url, content=body, headers={"X-DineOS-Signature": sign(body, new)})
    assert ok.json() == {"result": "new"}

    # Another restaurant can't rotate it (RLS hides the row), and staff can't rotate at all.
    path = f"/v1/integrations/{connected['id']}/rotate-secret"
    assert (await client.post(path, headers=auth_headers(other))).status_code == 404
    assert (await client.post(path, headers=auth_headers(tenant, "staff"))).status_code == 403
    assert (
        await client.get("/v1/integrations", headers=auth_headers(tenant, "staff"))
    ).status_code == 403


async def test_auto_accept_toggles_and_rotate_is_pickup_only(
    client: AsyncClient, make_tenant: MakeTenant
) -> None:
    tenant, other = await make_tenant(), await make_tenant()
    owner = auth_headers(tenant)
    store = (
        await client.post(
            "/v1/integrations",
            json={"provider": "doordash", "external_store_id": f"store-{tenant}"},
            headers=owner,
        )
    ).json()
    assert store["auto_accept"] is True and store["secret"] is None and store["status"] == "pending"
    off = await client.patch(
        f"/v1/integrations/{store['id']}", json={"auto_accept": False}, headers=owner
    )
    assert off.status_code == 200 and off.json()["auto_accept"] is False
    listed = (await client.get("/v1/integrations", headers=owner)).json()["items"]
    assert listed[0]["auto_accept"] is False
    path = f"/v1/integrations/{store['id']}"
    assert (
        await client.patch(path, json={"auto_accept": True}, headers=auth_headers(other))
    ).status_code == 404
    assert (
        await client.post(f"{path}/rotate-secret", headers=owner)
    ).status_code == 404  # not pickup


def doordash_order(order_id: str = "dd-1") -> bytes:
    """The documented envelope; the order fields inside are unverified (see doordash.py)."""
    return json.dumps(
        {
            "event": {"type": "OrderCreate", "status": "NEW"},
            "order": {
                "id": order_id,
                "store": {"merchant_supplied_id": "dd-store-1"},
                "categories": [{"items": [{"name": "Dal", "quantity": 2, "price": 1099}]}],
                "tax": 150,
                "merchant_tip_amount": 300,
            },
        }
    ).encode()


async def test_doordash_webhook_behind_its_flag(
    client: AsyncClient, make_tenant: MakeTenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = "/v1/webhooks/doordash"
    assert (await client.post(url, content=doordash_order())).status_code == 503  # flag off
    monkeypatch.setattr(settings, "doordash_webhook_secret", "Basic dGVzdDp0ZXN0")
    auth = {"Authorization": "Basic dGVzdDp0ZXN0"}
    assert (await client.post(url, content=doordash_order())).status_code == 401
    assert (
        await client.post(url, content=doordash_order(), headers={"Authorization": "Basic x"})
    ).status_code == 401
    # Unknown store: a non-2xx, which DoorDash treats as a failed order.
    assert (await client.post(url, content=doordash_order(), headers=auth)).status_code == 404

    tenant = await make_tenant()
    connected = await client.post(
        "/v1/integrations",
        json={"provider": "doordash", "external_store_id": "dd-store-1"},
        headers=auth_headers(tenant),
    )
    assert connected.status_code == 201, connected.text
    # A pending claim routes nothing (DoorDash is told the order failed) until verified.
    assert (await client.post(url, content=doordash_order(), headers=auth)).status_code == 404
    await cli.verify(UUID(connected.json()["id"]))
    for _ in range(2):  # DoorDash retries up to 3 times: the second is a duplicate
        assert (await client.post(url, content=doordash_order(), headers=auth)).status_code == 200
    assert await scalar("SELECT count(*) FROM order_events WHERE tenant_id = :t", t=tenant) == 1
    await project_pending(tenant)
    total = "SELECT total_cents FROM orders WHERE tenant_id = :t AND external_id = 'dd-1'"
    assert await scalar(total, t=tenant) == 2 * 1099 + 150 + 300
