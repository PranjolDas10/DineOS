"""Live order feed: GET /v1/orders/stream as Server-Sent Events.

Each SSE connection subscribes to its restaurant's Redis pub/sub channel, where the Celery
projection task publishes after its commit (orders/tasks.py). Every API replica hears every
message, so the feed works the same with one replica or N (--scale api=N).

Resume: the SSE id is the order event id (a UUIDv7, so ids sort by time). A client that
reconnects with Last-Event-ID first gets every order whose applied event is newer, read from
Postgres, then the live messages. It subscribes before reading, so nothing falls in the gap,
and a live message the backlog already covered is skipped by id. Best effort: projections
commit out of id order, so a slow one can be missed; clients re-sync on every (re)connect.

Auth is checked once, at connect, so the stream ends when the access token expires: the
client reconnects with a fresh token and its role is checked again.
"""

import json
import time
from collections.abc import AsyncGenerator
from typing import Any
from uuid import UUID

import redis.asyncio as aioredis
from fastapi import Request
from redis.asyncio.client import PubSub
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.orders import service
from app.orders.models import Order
from app.orders.tasks import feed_channel

HEARTBEAT_SECONDS = 15.0
BACKLOG_LIMIT = 500  # a client gone longer than this many changes resyncs by reloading
_redis = aioredis.from_url(settings.redis_url)


def _event(change: dict[str, Any]) -> str:
    return f"id: {change['event_id']}\nevent: order\ndata: {json.dumps(change)}\n\n"


async def open_stream(
    session: AsyncSession,
    tenant_id: str,
    last_event_id: str | None,
    request: Request,
    expires_at: float,
) -> AsyncGenerator[str]:
    """Subscribe, read the backlog (inside the request, while its DB session is open), and
    return the generator that streams the rest until the client leaves or expires_at."""
    pubsub = _redis.pubsub()
    await pubsub.subscribe(feed_channel(tenant_id))
    try:
        backlog = await _backlog(session, last_event_id)
    except BaseException:
        await pubsub.aclose()  # type: ignore[no-untyped-call]
        raise
    return _generate(pubsub, backlog, request, expires_at)


async def _backlog(session: AsyncSession, last_event_id: str | None) -> list[dict[str, Any]]:
    try:
        since = UUID(last_event_id) if last_event_id else None
    except ValueError:
        since = None  # not one of our ids: no backlog, just the live feed
    backlog: list[dict[str, Any]] = []
    if since is not None:
        rows = await session.scalars(
            select(Order)
            .where(Order.event_id > since)
            .order_by(Order.event_id)
            .limit(BACKLOG_LIMIT)
        )
        backlog = [
            {"result": "resync", "event_id": str(o.event_id), "order": service.feed_order(o)}
            for o in rows
        ]
    return backlog


async def _generate(
    pubsub: PubSub, backlog: list[dict[str, Any]], request: Request, expires_at: float
) -> AsyncGenerator[str]:
    sent = {change["event_id"] for change in backlog}
    try:
        # retry: how long the browser waits before reconnecting. The comment flushes headers.
        yield "retry: 3000\n: connected\n\n"
        for change in backlog:
            yield _event(change)
        while time.time() < expires_at and not await request.is_disconnected():
            message = await pubsub.get_message(
                ignore_subscribe_messages=True, timeout=HEARTBEAT_SECONDS
            )
            if message is None:
                yield ": heartbeat\n\n"  # keeps proxies from closing an idle connection
                continue
            try:
                change = json.loads(message["data"])
                event_id = change["event_id"]
            except (ValueError, KeyError, TypeError):
                continue  # not a feed message: never end the stream over it
            if event_id in sent:  # the backlog already carried it
                continue
            yield _event(change)
    finally:
        await pubsub.aclose()  # type: ignore[no-untyped-call]
