"""Live order feed: SSE from the Redis channel, tenant-scoped, resumable with Last-Event-ID.

httpx's ASGI transport buffers a whole response, which never ends for a stream, so the
generator is read directly; the HTTP layer is checked for auth only."""

import asyncio
import json
import time
from collections.abc import AsyncGenerator
from typing import Any, cast
from uuid import UUID

import pytest
import redis.asyncio as aioredis
from fastapi import Request
from httpx import AsyncClient
from sqlalchemy import text

from app.config import settings
from app.db import SessionLocal, set_tenant
from app.orders import service, stream, tasks
from tests.conftest import MakeTenant, auth_headers

pytestmark = pytest.mark.anyio


async def add_order(tenant: UUID, external_id: str) -> dict[str, Any]:
    """Ingest and project in-process; returns the change the Celery task would publish."""
    body = {
        "external_id": external_id,
        "channel": "pickup",
        "placed_at": "2026-11-29T18:00:00+00:00",
        "tax_cents": 0,
        "tip_cents": 0,
        "items": [
            {"name": "Dal", "quantity": "1", "unit_price_cents": 900, "line_total_cents": 900}
        ],
    }
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant)
        await service.ingest(session, "pickup", body, None)
        event_id = await session.scalar(
            text("SELECT event_id FROM order_outbox ORDER BY event_id DESC LIMIT 1")
        )
        change = await service.project_event(session, event_id)
        await session.execute(text("DELETE FROM order_outbox"))
    assert change is not None
    return change


async def publish(tenant: UUID, change: dict[str, Any]) -> None:
    client = aioredis.from_url(settings.redis_url)
    await client.publish(tasks.feed_channel(tenant), json.dumps(change))
    await client.aclose()


class Client:
    """The one thing the generator asks the request: did the client go away?"""

    async def is_disconnected(self) -> bool:
        return False


async def open_feed(tenant: UUID, last_event_id: str | None = None) -> AsyncGenerator[str]:
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant)
        feed = await stream.open_stream(
            session, str(tenant), last_event_id, cast(Request, Client()), time.time() + 60
        )
    assert (await anext(feed)).startswith("retry: 3000")
    return feed


async def next_event(feed: AsyncGenerator[str]) -> dict[str, Any]:
    """The next order event, skipping heartbeats; fails instead of hanging."""
    while True:
        chunk = await asyncio.wait_for(anext(feed), timeout=20)
        if not chunk.startswith(":"):
            lines = dict(line.split(": ", 1) for line in chunk.strip().split("\n"))
            data: dict[str, Any] = json.loads(lines["data"])
            assert (lines["event"], lines["id"]) == ("order", data["event_id"])
            return data


async def test_stream_needs_a_manager(client: AsyncClient, make_tenant: MakeTenant) -> None:
    tenant = await make_tenant()
    assert (await client.get("/v1/orders/stream")).status_code == 401
    staff = auth_headers(tenant, "staff")
    assert (await client.get("/v1/orders/stream", headers=staff)).status_code == 403


async def test_feed_is_live_and_scoped_to_one_restaurant(make_tenant: MakeTenant) -> None:
    mine, theirs = await make_tenant(), await make_tenant()
    feed = await open_feed(mine)
    await publish(theirs, await add_order(theirs, "theirs-1"))  # another restaurant's channel
    await publish(mine, await add_order(mine, "web-1"))
    change = await next_event(feed)
    assert (change["result"], change["order"]["external_id"]) == ("new", "web-1")
    await feed.aclose()


async def test_reconnect_with_last_event_id_replays_what_was_missed(
    make_tenant: MakeTenant,
) -> None:
    tenant = await make_tenant()
    first = await add_order(tenant, "web-1")
    missed = await add_order(tenant, "web-2")  # changed while the client was away
    feed = await open_feed(tenant, last_event_id=first["event_id"])
    resync = await next_event(feed)
    assert (resync["result"], resync["order"]["external_id"]) == ("resync", "web-2")
    # The live copy of a change the backlog already sent is skipped; the next one comes through.
    await publish(tenant, missed)
    later = await add_order(tenant, "web-3")
    await publish(tenant, later)
    assert (await next_event(feed))["order"]["external_id"] == "web-3"
    await feed.aclose()


async def test_stream_ends_when_the_token_expires(make_tenant: MakeTenant) -> None:
    tenant = await make_tenant()
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant)
        feed = await stream.open_stream(
            session, str(tenant), None, cast(Request, Client()), time.time() - 1
        )
    assert (await anext(feed)).startswith("retry: 3000")
    with pytest.raises(StopAsyncIteration):  # the client reconnects with a fresh token
        await asyncio.wait_for(anext(feed), timeout=5)
