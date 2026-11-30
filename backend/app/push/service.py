"""Public interface of the push module: phone notifications for alerts, sent by a job."""

import logging
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app import jobs
from app.auth import service as auth
from app.push import fcm

log = logging.getLogger(__name__)

# Where a tapped notification opens in the Android app (its route names). Unknown kinds open
# the alerts list.
TARGETS = {"checklist_overdue": "today", "low_stock": "count", "price_change": "price_alerts"}


async def alert_created(
    session: AsyncSession, alert_id: UUID, kind: str, title: str, body: str
) -> None:
    """Enqueue the push in the caller's transaction (the alert and its push commit together).
    With FCM unconfigured this only logs, so an alert never fails because push is off."""
    if not fcm.enabled():
        log.debug("push off (FCM_SERVICE_ACCOUNT_JSON unset): alert %s not pushed", alert_id)
        return
    await jobs.enqueue(
        session,
        "push_alert",
        {"alert_id": str(alert_id), "kind": kind, "title": title, "body": body},
    )


def message(token: str, payload: dict[str, Any]) -> dict[str, Any]:
    """The FCM message for one device. The tag is the alert id, so a retried job replaces the
    notification already on the phone instead of showing it twice."""
    kind = payload["kind"]
    return {
        "token": token,
        "notification": {"title": payload["title"], "body": payload["body"]},
        "data": {
            "alert_id": payload["alert_id"],
            "kind": kind,
            "target": TARGETS.get(kind, "alerts"),
        },
        "android": {
            "priority": "high",
            "notification": {"channel_id": kind, "tag": payload["alert_id"]},
        },
    }


@jobs.job("push_alert")
async def push_alert(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Fan out to every device of the tenant. At-least-once: a retry re-sends, and the tag
    collapses the duplicate on the phone. Price alerts carry costs, so only owners' and
    managers' phones get them."""
    if not fcm.enabled():
        return
    if payload["kind"] == "price_change":
        users = await auth.user_ids_with_role(session, auth.MANAGERS)
        query = text("SELECT token FROM devices WHERE user_id = ANY(:u) ORDER BY id")
        tokens = (await session.scalars(query, {"u": users})).all()
    else:
        tokens = (await session.scalars(text("SELECT token FROM devices ORDER BY id"))).all()
    for token in tokens:
        if await fcm.send(message(token, payload)) == "unregistered":
            await session.execute(text("DELETE FROM devices WHERE token = :t"), {"t": token})
            log.info("push: dropped an unregistered device token")


async def register(session: AsyncSession, user_id: UUID, token: str, platform: str) -> None:
    """Upsert by token: a re-register (every sign-in and app start) refreshes last_seen_at and
    moves the token to whoever signed in on that phone."""
    await session.execute(
        text(
            "INSERT INTO devices (user_id, token, platform) VALUES (:u, :t, :p)"
            " ON CONFLICT (tenant_id, token) DO UPDATE"
            " SET user_id = EXCLUDED.user_id, platform = EXCLUDED.platform, last_seen_at = now()"
        ),
        {"u": user_id, "t": token, "p": platform},
    )


async def unregister(session: AsyncSession, token: str) -> None:
    await session.execute(text("DELETE FROM devices WHERE token = :t"), {"t": token})
