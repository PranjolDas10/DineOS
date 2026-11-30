"""Celery for order ingestion: the outbox relay and the projection task.

  handler txn: order_events row + order_outbox row   (Postgres, atomic)
  relay:       claim outbox rows -> publish to Celery -> delete them   (one transaction)
  Celery task: project the event (advisory lock per order) -> commit -> publish to the feed

Why each step is safe:
- Broker down: publishing raises, the relay's transaction rolls back, the rows stay and the
  next pass retries them. No order is lost between Postgres and Redis.
- Relay dies after publishing, before its commit: the rows are published again. Delivery is
  at-least-once, and projecting an event twice changes nothing (orders/service.py).
- Worker dies mid-task: acks_late + reject_on_worker_lost put the message back on the queue.
- A task that keeps failing retries with backoff; the event stays in order_events, so
  POST /v1/orders/replay rebuilds the order whatever happened to the message.

Only order ingestion runs here. Every other background job stays on the Postgres jobs table.
Worker: celery -A app.orders.tasks worker
"""

import asyncio
import json
import logging
from collections.abc import Coroutine
from typing import Any
from uuid import UUID

import redis
from celery import Celery
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings
from app.db import SessionLocal, set_tenant
from app.orders import service

log = logging.getLogger(__name__)

celery = Celery("dineos", broker=settings.celery_broker_url)
celery.conf.update(
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_ignore_result=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    task_serializer="json",
    accept_content=["json"],
)

RELAY_BATCH = 200


def feed_channel(tenant_id: UUID | str) -> str:
    """Redis pub/sub channel of one restaurant's live order feed."""
    return f"orders:{tenant_id}"


class _Process:
    """Event loop, DB engine and Redis client of one worker process (or test thread). Async
    engines are bound to the loop that opened their connections, so the task can't share the
    API's engine and must not open a new loop per task."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        engine = create_async_engine(settings.database_url, pool_pre_ping=True)
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)
        self.redis = redis.Redis.from_url(settings.redis_url)

    def run(self, coro: Coroutine[Any, Any, dict[str, Any] | None]) -> dict[str, Any] | None:
        return self.loop.run_until_complete(coro)


_process: _Process | None = None


async def _project(
    sessions: async_sessionmaker[AsyncSession], tenant_id: UUID, event_id: UUID
) -> dict[str, Any] | None:
    async with sessions() as session, session.begin():
        await set_tenant(session, tenant_id)
        return await service.project_event(session, event_id)


@celery.task(
    name="orders.project_event",
    # Transient failures only (database or broker unreachable). A deterministic error (a
    # malformed stored event) would fail the same way forever: it is logged and dropped,
    # and the event stays in order_events for a replay once the bug is fixed.
    autoretry_for=(OSError, DBAPIError, redis.RedisError),
    retry_backoff=True,
    retry_backoff_max=600,
    max_retries=None,
)
def project_event(tenant_id: str, event_id: str) -> None:
    global _process
    if _process is None:
        _process = _Process()
    change = _process.run(_project(_process.sessions, UUID(tenant_id), UUID(event_id)))
    if change is not None:
        # After the commit, so a client that refetches on this message sees the new row.
        # Not retried: a rerun would find the event applied and publish nothing. The feed is
        # a hint; clients resync on reconnect (Last-Event-ID) or by polling.
        try:
            _process.redis.publish(feed_channel(tenant_id), json.dumps(change))
        except redis.RedisError:
            log.warning("live feed publish failed for event %s", event_id)


async def relay_once(limit: int = RELAY_BATCH) -> int:
    """Publish up to `limit` outbox rows to Celery. Returns how many. Raises (and keeps every
    row) if the broker refuses one."""
    async with SessionLocal() as session, session.begin():
        rows = (
            await session.execute(text("SELECT * FROM claim_order_outbox(:n)"), {"n": limit})
        ).all()
        for row in rows:
            # retry=False: fail now and leave the row, rather than block the relay retrying.
            # ponytail: a blocking publish inside the async loop; fine for the one relay loop.
            celery.send_task(
                "orders.project_event", (str(row.tenant_id), str(row.event_id)), retry=False
            )
        if rows:
            await session.execute(
                text("SELECT ack_order_outbox(:ids)"), {"ids": [r.event_id for r in rows]}
            )
        return len(rows)
