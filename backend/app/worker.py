"""Background worker: python -m app.worker. Run more processes for more parallelism
(docker compose up --scale worker=3); SKIP LOCKED keeps them from colliding.

Each pass also relays the order outbox to Celery (orders/tasks.py); the Celery worker, not
this one, projects the orders. An idle worker sleeps until Postgres notifies it of new work
(LISTEN/NOTIFY), or for at most POLL_SECONDS."""

import asyncio
import contextlib
import logging
import time

import asyncpg
from sqlalchemy import text
from sqlalchemy.engine import make_url

from app import jobs

# Importing a module registers its @jobs.job handlers.
from app.checklists import service as _checklists  # noqa: F401
from app.config import settings
from app.db import SessionLocal
from app.integrations import service as _integrations  # noqa: F401
from app.inventory import service as _inventory  # noqa: F401
from app.ledger import service as _ledger  # noqa: F401
from app.observability import setup_logging, start_metrics_server
from app.orders import service as _orders  # noqa: F401
from app.orders import tasks as order_tasks
from app.push import service as _push  # noqa: F401
from app.receipts import service as _receipts  # noqa: F401

POLL_SECONDS = 1.0  # fallback when no wake-up arrives (scheduled jobs, a dropped listener)
WAKE_CHANNEL = "dineos_wake"  # NOTIFY on every jobs / order_outbox insert (migration 0032)
KEEP_DONE_DAYS = 7  # done jobs older than this are deleted; failed ones stay
PRUNE_EVERY_SECONDS = 3600
# Uber cancels an order nobody accepted within 11.5 minutes, and accepting happens in this
# job: it must not wait behind a ledger backlog (measured: docs/architecture.md, load test).
URGENT = ["sync_uber_eats_order"]  # has its own claim index (migration 0020)
log = logging.getLogger(__name__)
_tasks: set[asyncio.Task[None]] = set()


async def listen(wake: asyncio.Event) -> None:
    """Hold one LISTEN connection and set `wake` on each notification. Reconnects after a
    drop; until then the main loop's poll covers the gap."""
    dsn = make_url(settings.database_url).set(drivername="postgresql")
    while True:
        try:
            conn = await asyncpg.connect(dsn.render_as_string(hide_password=False))
            await conn.add_listener(WAKE_CHANNEL, lambda *_: wake.set())
            while not conn.is_closed():
                await asyncio.sleep(30)
                await conn.execute("SELECT 1")  # notices a dead connection
        except Exception:
            log.warning("worker wake-up listener down; polling every %ss", POLL_SECONDS)
            await asyncio.sleep(5)


async def prune() -> None:
    async with SessionLocal() as session, session.begin():
        while await session.scalar(text("SELECT prune_jobs(:d)"), {"d": KEEP_DONE_DAYS}):
            pass


async def main() -> None:
    setup_logging()
    start_metrics_server(settings.metrics_port)
    wake = asyncio.Event()
    _tasks.add(asyncio.create_task(listen(wake)))  # held: the loop keeps only weak refs
    next_prune = 0.0
    while True:
        wake.clear()  # before looking for work, so a wake-up during the look isn't lost
        if time.monotonic() >= next_prune:
            next_prune = time.monotonic() + PRUNE_EVERY_SECONDS
            try:
                await prune()
            except Exception:
                log.exception("job pruning failed; next try in an hour")
        try:
            relayed = await order_tasks.relay_once()
        except Exception:  # broker down: the outbox keeps every row, the next pass retries
            log.exception("order outbox relay failed; rows kept for the next pass")
            relayed = 0
        if await jobs.run_next(URGENT) is None and relayed == 0:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(wake.wait(), POLL_SECONDS)


if __name__ == "__main__":
    asyncio.run(main())
