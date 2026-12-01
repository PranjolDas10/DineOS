"""Delivery-platform integrations: store mapping, webhook intake, order sync.

Why a webhook is only a trigger: Uber Eats retries unacknowledged webhooks and does not
guarantee their order, so an "order updated" webhook can arrive after a newer one. Applying
webhook contents would let an old version overwrite a new one. Instead each webhook enqueues
a sync job, and the job fetches the order's *current* state from Uber and ingests that.

Why that is enough: sync jobs for one order run one at a time (a transaction-scoped advisory
lock on the order id), and each one reads the latest state at the moment it runs. So the
snapshots are applied in the order they were fetched, each at least as new as the last, and
the order inbox's own rule (a newer event id wins, see orders/service.py) never sees them out
of order. Duplicate webhooks are dropped by event id before any work is queued.

Pickup and DoorDash push the whole order in the webhook, so their handlers ingest it directly
(event + outbox row in the request's transaction) and answer. Pickup carries a version number
per order, so a late redelivery of an older version is dropped as stale; DoorDash sends an
order once (OrderCreate), so it is version 1 and every retry is a duplicate.
"""

import hmac
import json
import logging
import secrets
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app import jobs
from app.api import Problem
from app.config import settings
from app.db import SessionLocal, set_tenant
from app.integrations import doordash, pickup, uber_eats
from app.orders import service as orders

log = logging.getLogger(__name__)

SOURCE = "uber_eats"  # order_events.source for orders that came from Uber's API
CHANNEL = "ubereats"  # same channel name the CSV exports use, so reports group them together
ORDER_EVENTS = {"orders.notification", "orders.cancel", "orders.failure"}
CANCELLED_STATES = {"DENIED", "CANCELED"}


def _cents(money: Any) -> int:
    """Uber money is {"amount": int in the smallest unit, ...}; absent means zero."""
    return int(money["amount"]) if isinstance(money, dict) and "amount" in money else 0


def to_order_payload(order: dict[str, Any]) -> dict[str, Any]:
    """Uber order -> the inbox's canonical order payload (see orders/parsing.py Order.payload).
    Raises KeyError/ValueError on a malformed order, which fails the job loudly.
    No customer: Uber gives a first name, a last initial and an anonymized phone, and no id that
    outlives the order, so there is nothing to recognise a returning eater by."""
    charges = (order.get("payment") or {}).get("charges") or {}
    cart_charges = (order.get("cart") or {}).get("charges") or {}
    items = []
    for item in (order.get("cart") or {}).get("items") or []:
        quantity = int(item["quantity"])
        price = item.get("price") or {}
        unit = _cents(price.get("unit_price"))
        total = _cents(price.get("total_price")) if "total_price" in price else unit * quantity
        items.append(
            {
                "name": item["title"],
                "quantity": str(quantity),
                "unit_price_cents": unit,
                "line_total_cents": total,
            }
        )
    payload: dict[str, Any] = {
        "external_id": order["id"],
        "channel": CHANNEL,
        "placed_at": _utc_iso(order["placed_at"]),
        "tax_cents": _cents(charges.get("tax")),
        "tip_cents": _cents(charges.get("tip") or cart_charges.get("tip")),
        "items": items,
    }
    if order.get("current_state") in CANCELLED_STATES:
        payload["status"] = "cancelled"  # only when cancelled: see project() in orders/service.py
    return payload


def _utc_iso(value: str) -> str:
    placed = datetime.fromisoformat(value)
    if placed.tzinfo is None:
        raise ValueError(f"placed_at without a UTC offset: {value!r}")
    return placed.astimezone(UTC).isoformat()


async def receive_uber_eats(body: bytes, signature: str | None) -> None:
    """Verify, deduplicate and queue. Answers fast: Uber retries anything that isn't a 200."""
    secret = settings.uber_eats_client_secret
    if not secret:
        raise Problem(503, "Uber Eats is not configured on this server.")
    if not uber_eats.verify_signature(body, signature, secret):
        raise Problem(401, "Invalid webhook signature.")
    try:
        event = json.loads(body)
    except ValueError:
        raise Problem(400, "Body is not JSON.") from None
    event_type = event.get("event_type")
    if event_type not in ORDER_EVENTS:
        return  # store status and other events: acknowledged, not used
    meta = event.get("meta") or {}
    event_id, store_id, order_id = (
        event.get("event_id"),
        meta.get("user_id"),
        meta.get("resource_id"),
    )
    if not all(isinstance(v, str) and v for v in (event_id, store_id, order_id)):
        raise Problem(400, "Webhook is missing event_id, meta.user_id or meta.resource_id.")

    async with SessionLocal() as session, session.begin():
        found = (
            await session.execute(
                text("SELECT tenant_id, auto_accept FROM integration_for_store(:p, :s)"),
                {"p": SOURCE, "s": store_id},
            )
        ).one_or_none()
        if found is None:
            # Acknowledge anyway: Uber retrying a store nobody connected can't succeed later.
            log.warning("uber_eats webhook for unknown store %s", store_id)
            return
        await set_tenant(session, found.tenant_id)
        delivery = await session.scalar(
            text(
                "INSERT INTO webhook_deliveries (provider, event_id, event_type, body)"
                " VALUES (:p, :e, :t, CAST(:b AS jsonb))"
                " ON CONFLICT (tenant_id, provider, event_id) DO NOTHING RETURNING id"
            ),
            {"p": SOURCE, "e": event_id, "t": event_type, "b": json.dumps(event)},
        )
        if delivery is None:
            return  # a retry of a webhook we already queued
        await jobs.enqueue(
            session,
            "sync_uber_eats_order",
            {
                "order_id": order_id,
                "accept": event_type == "orders.notification" and found.auto_accept,
            },
            dedupe_key=f"uber_eats_delivery:{delivery}",
        )


@jobs.job("sync_uber_eats_order")
async def sync_uber_eats_order(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Fetch the order's current state and ingest it (see the module docstring for why this
    is safe however webhooks arrive). Safe to run twice: ingest drops an unchanged order, and
    the order is accepted only while Uber still says CREATED."""
    order_id = payload["order_id"]
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"{SOURCE}:{order_id}"},
    )
    order = await uber_eats.get_order(order_id)
    await orders.ingest(session, SOURCE, to_order_payload(order), None)
    if payload.get("accept") and order.get("current_state") == "CREATED":
        # Last, so a failed ingest never accepts an order we didn't record. If the commit
        # fails after this, the retry refetches, sees ACCEPTED and doesn't accept again.
        await uber_eats.accept_order(order_id)


async def receive_pickup(tenant_id: UUID, body: bytes, signature: str | None) -> str:
    """The restaurant's own site / phone system: HMAC-signed with its per-restaurant secret.
    Returns new / updated / duplicate / stale, so the sender can log what happened."""
    async with SessionLocal() as session, session.begin():
        found = (
            await session.execute(
                text("SELECT tenant_id, secret FROM integration_for_store(:p, :s)"),
                {"p": pickup.SOURCE, "s": str(tenant_id)},
            )
        ).one_or_none()
        if found is None or not found.secret:
            raise Problem(404, "Pickup orders are not connected for this restaurant.")
        if not uber_eats.verify_signature(body, signature, found.secret):  # same HMAC scheme
            raise Problem(401, "Invalid webhook signature.")
        order = pickup.parse(body)
        await set_tenant(session, found.tenant_id)
        return await orders.ingest(
            session, pickup.SOURCE, pickup.to_order_payload(order), None, order.version
        )


async def receive_doordash(body: bytes, authorization: str | None) -> None:
    """DoorDash Marketplace order webhook. A 200 tells DoorDash the order succeeded (their
    synchronous confirmation), so this answers only after the order is recorded."""
    expected = settings.doordash_webhook_secret
    if not expected:
        raise Problem(503, "DoorDash is not configured on this server.")
    given = (authorization or "").encode("latin-1", "replace")
    if not hmac.compare_digest(given, expected.encode()):
        raise Problem(401, "Invalid webhook authorization.")
    try:
        event = json.loads(body)
    except ValueError:
        raise Problem(400, "Body is not JSON.") from None
    if not isinstance(event, dict) or (event.get("event") or {}).get("type") != "OrderCreate":
        return  # other events: acknowledged, not used
    try:
        order = event["order"]
        store_id = doordash.store_id(order)
        canonical = doordash.to_order_payload(order, datetime.now(UTC))
    except (KeyError, TypeError, ValueError, AttributeError):
        raise Problem(400, "Malformed DoorDash order.") from None
    async with SessionLocal() as session, session.begin():
        found = (
            await session.execute(
                text("SELECT tenant_id FROM integration_for_store(:p, :s)"),
                {"p": doordash.SOURCE, "s": store_id},
            )
        ).one_or_none()
        if found is None:
            # A non-2xx tells DoorDash the order failed, which is true: nobody will cook it.
            log.warning("doordash webhook for unknown store %s", store_id)
            raise Problem(404, "Store is not connected.")
        await set_tenant(session, found.tenant_id)
        # Sequence 1: OrderCreate comes once per order, so a retry (its placed_at is the new
        # receive time, so its content differs) is still a duplicate.
        await orders.ingest(session, doordash.SOURCE, canonical, None, sequence=1)


PROVIDERS = (SOURCE, doordash.SOURCE, pickup.SOURCE)
COLUMNS = "id, provider, external_store_id, auto_accept, secret, created_at"


async def list_integrations(session: AsyncSession) -> list[dict[str, Any]]:
    """The signing secret is never listed: it is shown once, when made (connect, rotate)."""
    rows = await session.execute(text(f"SELECT {COLUMNS} FROM integrations ORDER BY id"))
    return [{**r._mapping, "secret": None} for r in rows]


async def connect(
    session: AsyncSession,
    tenant_id: UUID,
    provider: str,
    external_store_id: str | None,
    auto_accept: bool,
) -> dict[str, Any]:
    """Idempotent: connecting the same store again returns the existing connection, without
    its secret (shown when it was made; rotating gives a new one).
    Pickup has no platform store: it is keyed by the restaurant and gets a signing secret."""
    if provider not in PROVIDERS:
        raise Problem(422, f"Unknown provider; supported: {', '.join(PROVIDERS)}.")
    secret = None
    if provider == pickup.SOURCE:
        external_store_id, secret = str(tenant_id), secrets.token_urlsafe(32)
    elif not external_store_id:
        raise Problem(422, "external_store_id is required for this provider.")
    row = (
        await session.execute(
            text(
                "INSERT INTO integrations (provider, external_store_id, auto_accept, secret)"
                " VALUES (:p, :s, :a, :k) ON CONFLICT (provider, external_store_id) DO NOTHING"
                f" RETURNING {COLUMNS}"
            ),
            {"p": provider, "s": external_store_id, "a": auto_accept, "k": secret},
        )
    ).one_or_none()
    if row is not None:
        return dict(row._mapping)  # new: the only time (besides rotate) its secret is returned
    row = (
        await session.execute(
            text(
                f"SELECT {COLUMNS} FROM integrations WHERE provider = :p AND external_store_id = :s"
            ),
            {"p": provider, "s": external_store_id},
        )
    ).one_or_none()
    if row is None:  # the store exists but RLS hides it: another restaurant owns it
        raise Problem(409, "This store is already connected to another restaurant.")
    return {**row._mapping, "secret": None}


async def update_auto_accept(
    session: AsyncSession, integration_id: UUID, auto_accept: bool
) -> dict[str, Any]:
    row = (
        await session.execute(
            text(
                "UPDATE integrations SET auto_accept = :a, version = version + 1,"
                " updated_at = now()"
                f" WHERE id = :i RETURNING {COLUMNS}"
            ),
            {"a": auto_accept, "i": integration_id},
        )
    ).one_or_none()
    if row is None:
        raise Problem(404, "Integration not found.")
    return {**row._mapping, "secret": None}


async def rotate_secret(session: AsyncSession, integration_id: UUID) -> dict[str, Any]:
    """New pickup signing secret; the old one stops working at once. Returned this once."""
    row = (
        await session.execute(
            text(
                "UPDATE integrations SET secret = :k, version = version + 1, updated_at = now()"
                f" WHERE id = :i AND provider = :p RETURNING {COLUMNS}"
            ),
            {"k": secrets.token_urlsafe(32), "i": integration_id, "p": pickup.SOURCE},
        )
    ).one_or_none()
    if row is None:
        raise Problem(404, "Pickup integration not found.")
    return dict(row._mapping)


async def disconnect(session: AsyncSession, integration_id: UUID) -> None:
    result = await session.execute(
        text("DELETE FROM integrations WHERE id = :i RETURNING id"), {"i": integration_id}
    )
    if result.first() is None:
        raise Problem(404, "Integration not found.")
