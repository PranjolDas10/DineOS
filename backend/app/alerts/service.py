"""Public interface of the alerts module: anything that needs the owner's attention."""

import logging
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.push import service as push

log = logging.getLogger(__name__)


async def notify(session: AsyncSession, kind: str, title: str, body: str) -> None:
    """Record an alert for the current tenant, in the caller's transaction, and queue its push
    to the owner's phones in that same transaction."""
    alert_id: UUID = await session.scalar(
        text("INSERT INTO alerts (kind, title, body) VALUES (:k, :t, :b) RETURNING id"),
        {"k": kind, "t": title, "b": body},
    )
    await push.alert_created(session, alert_id, kind, title, body)
    log.info("alert %s: %s", kind, title)
