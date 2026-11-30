"""Background worker: python -m app.worker. Run more processes for more parallelism
(docker compose up --scale worker=3); SKIP LOCKED keeps them from colliding.

Each pass also relays the order outbox to Celery (orders/tasks.py); the Celery worker, not
this one, projects the orders."""

import asyncio
import logging

from app import jobs

# Importing a module registers its @jobs.job handlers.
from app.checklists import service as _checklists  # noqa: F401
from app.config import settings
from app.integrations import service as _integrations  # noqa: F401
from app.inventory import service as _inventory  # noqa: F401
from app.ledger import service as _ledger  # noqa: F401
from app.observability import setup_logging, start_metrics_server
from app.orders import service as _orders  # noqa: F401
from app.orders import tasks as order_tasks
from app.push import service as _push  # noqa: F401
from app.receipts import service as _receipts  # noqa: F401

POLL_SECONDS = 1.0
# Uber cancels an order nobody accepted within 11.5 minutes, and accepting happens in this
# job: it must not wait behind a ledger backlog (measured: docs/architecture.md, load test).
URGENT = ["sync_uber_eats_order"]  # has its own claim index (migration 0020)
log = logging.getLogger(__name__)


async def main() -> None:
    setup_logging()
    start_metrics_server(settings.metrics_port)
    while True:
        try:
            relayed = await order_tasks.relay_once()
        except Exception:  # broker down: the outbox keeps every row, the next pass retries
            log.exception("order outbox relay failed; rows kept for the next pass")
            relayed = 0
        if await jobs.run_next(URGENT) is None and relayed == 0:
            # ponytail: polling; LISTEN/NOTIFY if idle-to-start latency ever matters
            await asyncio.sleep(POLL_SECONDS)


if __name__ == "__main__":
    asyncio.run(main())
