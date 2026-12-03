"""Order inbox: idempotent ingestion of POS / delivery-platform orders.

Flow: a handler (CSV import job, webhook) records each order version as an event plus an
outbox row, in one transaction. The relay (orders/tasks.py) hands outbox rows to Celery, and
a Celery task projects the event into orders/order_items and publishes it to the live feed.

Four layers make re-imports, retries and redeliveries harmless:
1. A retried POST /v1/imports with the same id enqueues nothing new.
2. ingest() drops a version equal to the order's latest one (a re-import, a redelivered
   webhook) and, for senders with a sequence number, one at or below the highest seen.
   A change back to earlier content (A -> B -> A) is a real version and is kept.
3. The order projection only moves forward: an event older than the one already applied
   (by event id, which is time-ordered) can't overwrite a newer version.
4. Every job and task is safe to run twice, because 2 and 3 hold inside it.
"""

import asyncio
import hashlib
import json
import re
import uuid
from collections import Counter
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, insert, literal_column, select, text, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app import crud, jobs, storage
from app.api import Problem
from app.inventory import service as inventory
from app.menu import service as menu
from app.orders import customers, parsing
from app.orders.customers import phone_customer as phone_customer  # public: adapters
from app.orders.customers import platform_customer as platform_customer  # use these two
from app.orders.models import Order, OrderEvent, OrderItem, SalesImport


def new_object_key(tenant_id: str) -> str:
    return f"{tenant_id}/imports/{uuid.uuid4()}.csv"


async def create_import(
    session: AsyncSession, tenant_id: str, values: dict[str, Any]
) -> SalesImport:
    if values["source"] not in parsing.PROFILES:
        raise Problem(422, f"Unknown source; supported: {', '.join(parsing.PROFILES)}.")
    shape = rf"{re.escape(tenant_id)}/imports/[0-9a-f-]{{36}}\.csv"
    if not re.fullmatch(shape, values["object_key"]):
        raise Problem(422, "object_key must come from POST /v1/imports/upload-url.")
    if "id" in values and (existing := await session.get(SalesImport, values["id"])):
        return existing  # retried request: don't import twice
    row = await crud.create(session, SalesImport, values)
    await jobs.enqueue(session, "import_sales", {"import_id": str(row.id)})
    return row


@jobs.job("import_sales")
async def import_sales(session: AsyncSession, payload: dict[str, Any]) -> None:
    imp = await session.get(SalesImport, UUID(payload["import_id"]))
    if imp is None or imp.status != "uploaded":
        return
    tz = ZoneInfo(await session.scalar(text("SELECT timezone FROM tenants")))
    try:
        raw = await asyncio.to_thread(
            storage.get_bytes, imp.object_key, storage.CSV_MAX_BYTES, "text/csv"
        )
        # utf-8-sig: files saved from Excel start with a byte-order mark.
        orders = parsing.parse_sales(raw.decode("utf-8-sig"), imp.source, tz)
    except (storage.Rejected, parsing.SalesFileError, UnicodeDecodeError) as exc:
        imp.status, imp.error = "failed", str(exc)[:2000]  # permanent: retrying won't fix the file
        return

    # One lock for the whole file instead of one per order: an export with thousands of
    # orders would otherwise exhaust Postgres's lock table (max_locks_per_transaction).
    # CSV sources only ever arrive through imports, so this lock covers every writer.
    await _lock(session, f"import:{imp.source}")
    counts: Counter[str] = Counter()
    for order in orders:
        counts[await ingest(session, imp.source, order.payload(), imp.id, locked=True)] += 1
    imp.status, imp.error = "imported", None
    imp.orders_new, imp.orders_updated = counts["new"], counts["updated"]
    imp.duplicates = counts["duplicate"] + counts["stale"]
    await analyze_tables(session)


async def analyze_tables(session: AsyncSession) -> None:
    """Refresh planner statistics after a bulk load. Until then the planner does not know the
    new rows exist and can pick a scan of the whole restaurant (migration 0033). Last in the
    job, so the table lock it takes is held only until commit."""
    await session.execute(text("SELECT analyze_ingest_tables()"))


async def _lock(session: AsyncSession, key: str) -> None:
    """Transaction-scoped advisory lock, per restaurant (the key includes the tenant)."""
    await session.execute(
        text(
            "SELECT pg_advisory_xact_lock("
            "hashtextextended(current_setting('app.tenant_id') || ':' || :k, 0))"
        ),
        {"k": key},
    )


async def lock_order(session: AsyncSession, source: str, external_id: str) -> None:
    """Serialize work on one order (ingest, projection, replay) until the transaction ends."""
    await _lock(session, f"order:{source}:{external_id}")


async def ingest(
    session: AsyncSession,
    source: str,
    payload: dict[str, Any],
    import_id: UUID | None,
    sequence: int | None = None,
    locked: bool = False,
) -> str:
    """Record one order version as an event and queue its projection (outbox). Returns new /
    updated / duplicate (same as the latest version) / stale (sequence below the highest).
    sequence: the sender's revision number, for senders that have one (pickup webhooks)."""
    external_id = payload["external_id"]
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).digest()
    if not locked:
        await lock_order(session, source, external_id)
    latest = (
        await session.execute(
            select(OrderEvent.content_sha256, func.max(OrderEvent.sequence).over())
            .where(OrderEvent.source == source, OrderEvent.external_id == external_id)
            .order_by(OrderEvent.id.desc())
            .limit(1)
        )
    ).one_or_none()
    same = False
    if latest is not None:
        latest_digest, max_sequence = latest
        if sequence is not None and max_sequence is not None and sequence <= max_sequence:
            return "duplicate" if sequence == max_sequence else "stale"
        same = latest_digest == digest
        if same and sequence is None:
            return "duplicate"
    event_id = await session.scalar(
        insert(OrderEvent)
        .values(
            source=source,
            external_id=external_id,
            content_sha256=digest,
            payload=payload,
            import_id=import_id,
            sequence=sequence,
        )
        .returning(OrderEvent.id)
    )
    if same:
        # Unchanged content at a higher sequence: nothing to project, but the event records
        # the new high-water mark, so an older, different version arriving late is stale.
        return "duplicate"
    await session.execute(text("INSERT INTO order_outbox (event_id) VALUES (:e)"), {"e": event_id})
    return "new" if latest is None else "updated"


async def project_event(session: AsyncSession, event_id: UUID) -> dict[str, Any] | None:
    """Project one stored event (the Celery task's body). Returns the order as the live feed
    shows it, or None if nothing changed (a stale or already-applied event, or an event that
    no longer exists). Safe to run any number of times."""
    event = await session.get(OrderEvent, event_id)
    if event is None:
        return None
    await lock_order(session, event.source, event.external_id)
    payload = event.payload
    menu_ids = await menu.menu_item_ids_by_name(session, {i["name"] for i in payload["items"]})
    result = await project(session, event.source, payload, event.id, menu_ids)
    if result == "stale":
        return None
    order = (
        await session.execute(
            select(Order).where(
                Order.source == event.source, Order.external_id == event.external_id
            )
        )
    ).scalar_one()
    return {"result": result, "event_id": str(event.id), "order": feed_order(order)}


def feed_order(order: Order) -> dict[str, Any]:
    """An order as the live feed carries it (the same fields as GET /v1/orders items)."""
    return {
        "id": str(order.id),
        "source": order.source,
        "external_id": order.external_id,
        "channel": order.channel,
        "status": order.status,
        "placed_at": order.placed_at.isoformat(),
        "subtotal_cents": order.subtotal_cents,
        "tax_cents": order.tax_cents,
        "tip_cents": order.tip_cents,
        "total_cents": order.total_cents,
    }


async def project_pending(session: AsyncSession) -> int:
    """Project this tenant's outbox in-process, without the broker (seed and tests)."""
    ids = list(await session.scalars(text("SELECT event_id FROM order_outbox ORDER BY event_id")))
    for event_id in ids:
        await project_event(session, event_id)
    await session.execute(text("DELETE FROM order_outbox WHERE event_id = ANY(:i)"), {"i": ids})
    return len(ids)


async def project(
    session: AsyncSession,
    source: str,
    payload: dict[str, Any],
    event_id: UUID,
    menu_ids: dict[str, UUID],
    force: bool = False,
) -> str:
    """Upsert the order from an event. Only moves forward: a newer event id wins, and with
    force (replay) the same event id is re-applied too, but never an older one, so a replay
    racing a live projection can't regress the order. Order ids stay stable."""
    items = payload["items"]
    subtotal = sum(i["line_total_cents"] for i in items)
    values = {
        "source": source,
        "external_id": payload["external_id"],
        "channel": payload["channel"],
        "placed_at": datetime.fromisoformat(payload["placed_at"]),
        # Absent means completed: CSV payloads never carried it, and adding the key to them
        # would change their content hash and turn every re-import into a "new version".
        "status": payload.get("status", "completed"),
        "subtotal_cents": subtotal,
        "tax_cents": payload["tax_cents"],
        "tip_cents": payload["tip_cents"],
        "total_cents": subtotal + payload["tax_cents"] + payload["tip_cents"],
        "event_id": event_id,
    }
    stmt = pg_insert(Order).values(**values)
    stmt = stmt.on_conflict_do_update(
        index_elements=["tenant_id", "source", "external_id"],
        set_={**{k: stmt.excluded[k] for k in values}, "updated_at": literal_column("now()")},
        where=(
            Order.event_id <= stmt.excluded.event_id
            if force
            else Order.event_id < stmt.excluded.event_id
        ),
    )
    # xmax = 0 only for a freshly inserted row: tells "new" from "updated" in one round trip.
    row = (
        (await session.execute(stmt.returning(Order.id, literal_column("xmax = 0").label("new"))))
        .mappings()
        .one_or_none()
    )
    if row is None:
        return "stale"
    order_id: UUID = row["id"]
    if payload.get("customer"):
        # After the guarded upsert, so a stale event can't touch the customer either. Only when
        # the payload names one: a version without it never un-links the order.
        customer_id = await customers.upsert(session, payload["customer"])
        await session.execute(
            update(Order).where(Order.id == order_id).values(customer_id=customer_id)
        )
    await session.execute(delete(OrderItem).where(OrderItem.order_id == order_id))
    if items:
        await session.execute(
            insert(OrderItem),
            [
                {
                    "order_id": order_id,
                    "position": n,
                    "name": i["name"],
                    "menu_item_id": menu_ids.get(i["name"].lower()),
                    "quantity": i["quantity"],
                    "unit_price_cents": i["unit_price_cents"],
                    "line_total_cents": i["line_total_cents"],
                }
                for n, i in enumerate(items)
            ],
        )
    # Outbox: posting to the ledger is enqueued in the same transaction as the change.
    # One posting job per order version (dedupe), so replays and retries never double-post.
    await jobs.enqueue(
        session, "post_order", {"order_id": str(order_id)}, dedupe_key=f"post_order:{event_id}"
    )
    # A replay can map items that were unmatched before (menu item added since), so it always
    # re-runs stock usage; the job posts only differences, so an extra run is harmless.
    await jobs.enqueue(
        session,
        "order_stock",
        {"order_id": str(order_id)},
        dedupe_key=None if force else f"order_stock:{event_id}",
    )
    return "new" if row["new"] else "updated"


@jobs.job("order_stock")
async def order_stock(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Take the order's theoretical ingredient usage (recipe portions x quantity sold) out of
    stock. Converges to the order's current version, so retries, edits and cancels all land
    right. Locked per order first, then read: a job for an older version that runs late reads
    the current order, never its own stale copy."""
    order_id = UUID(payload["order_id"])
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        {"k": f"order_stock:{order_id}"},
    )
    order = await order_for_posting(session, order_id)
    if order is None:
        return
    sold = [
        (i["menu_item_id"], Decimal(i["quantity"]))
        for i in order["items"]
        if i["menu_item_id"] is not None and order["status"] != "cancelled"
    ]
    usage = await menu.ingredient_usage(session, sold)
    await inventory.set_sale_usage(session, order_id, order["placed_at"], usage)


@jobs.job("replay_orders")
async def replay_orders(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Rebuild every order from its latest event (e.g. after a projection bug fix or after
    menu items were renamed, to re-map sold items). Idempotent."""
    latest = (
        await session.execute(
            select(OrderEvent.id, OrderEvent.source, OrderEvent.payload)
            .ext(distinct_on(OrderEvent.source, OrderEvent.external_id))
            .order_by(OrderEvent.source, OrderEvent.external_id, OrderEvent.id.desc())
        )
    ).all()
    names = {i["name"] for _, _, p in latest for i in p["items"]}
    menu_ids = await menu.menu_item_ids_by_name(session, names)
    for event_id, source, event_payload in latest:
        await project(session, source, event_payload, event_id, menu_ids, force=True)
    await analyze_tables(session)


async def order_for_posting(session: AsyncSession, order_id: UUID) -> dict[str, Any] | None:
    """Public read for the ledger: the order's current version with its items."""
    order = await session.get(Order, order_id)
    if order is None:
        return None
    items = await session.scalars(
        select(OrderItem).where(OrderItem.order_id == order_id).order_by(OrderItem.position)
    )
    return {
        "id": order.id,
        "event_id": order.event_id,
        "channel": order.channel,
        "status": order.status,
        "placed_at": order.placed_at,
        "subtotal_cents": order.subtotal_cents,
        "tax_cents": order.tax_cents,
        "tip_cents": order.tip_cents,
        "total_cents": order.total_cents,
        "items": [
            {
                "menu_item_id": i.menu_item_id,
                "quantity": i.quantity,
                "line_total_cents": i.line_total_cents,
            }
            for i in items
        ],
    }


# Sales in a window: orders first (orders_placed_idx), then each order's items by key. The items
# sit in an OFFSET 0 subquery so the planner can't turn this into a hash join over every item the
# restaurant ever sold: statistics are global, so it guesses one tenant's window badly and picks
# the scan (205 ms at two years of data; this shape reads only the window, about 10 ms).
_WINDOW_ITEMS = """
FROM orders o CROSS JOIN LATERAL (
    SELECT name, menu_item_id, quantity, line_total_cents FROM order_items i
    WHERE i.tenant_id = o.tenant_id AND i.order_id = o.id AND i.menu_item_id IS {match} NULL
    OFFSET 0
) i
WHERE o.placed_at >= :since AND o.status <> 'cancelled'
"""


async def units_sold(session: AsyncSession, since: datetime) -> dict[UUID, Decimal]:
    """Public read: how many of each menu item sold since a moment (mapped items only)."""
    rows = await session.execute(
        text(
            "SELECT i.menu_item_id, sum(i.quantity)"
            + _WINDOW_ITEMS.format(match="NOT")
            + " GROUP BY i.menu_item_id"
        ),
        {"since": since},
    )
    return {menu_item_id: qty for menu_item_id, qty in rows}


async def unmatched_sales(session: AsyncSession, since: datetime) -> list[dict[str, Any]]:
    """Sold item names that map to no menu item, biggest sales first. These sales carry no
    food cost in the ledger, so profit is overstated by whatever they cost to make. The fix
    is the owner's: add or rename the menu item, then replay."""
    rows = await session.execute(
        text(
            "SELECT min(i.name) AS name, sum(i.quantity) AS quantity,"
            " sum(i.line_total_cents) AS sales_cents, count(DISTINCT o.id) AS orders,"
            " max(o.placed_at) AS last_sold_at"
            + _WINDOW_ITEMS.format(match="")
            # The menu match ignores case, so the grouping does too.
            + " GROUP BY lower(i.name) ORDER BY sales_cents DESC, lower(i.name)"
        ),
        {"since": since},
    )
    return [dict(row) for row in rows.mappings()]


async def sales_channels(session: AsyncSession) -> set[str]:
    """Every channel the restaurant has sold through (empty: no sales yet)."""
    return set(await session.scalars(text("SELECT DISTINCT channel FROM orders")))
