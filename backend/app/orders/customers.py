"""Customers: people an order channel can identify, derived while orders are projected.

Identity per channel, because platforms hand out very different things:
- pickup (the restaurant's own site or phone system): the phone number.
- DoorDash: the platform's customer id (path unverified, see integrations/doordash.py).
- Uber Eats: nothing. Its order API gives a first name, a last initial and an anonymized phone
  that is only good for connecting a call; the one `id` it documents is scoped to the order.
- Dine-in CSV exports: no customer column. These stay anonymous (orders.customer_id is null).

Minimal personal data: the adapter reduces the person to {key, name, last4} before the order
is stored. `key` is an HMAC of the phone or platform id under a server-side key (a leaked
database can't be reversed with a phone-number dictionary without that key), `name` is the
first name and last initial, `last4` the last four phone digits for display. The raw phone and
the full name never reach order_events or customers.

Per-customer numbers (orders, spend, first and last order) are not stored. They are computed
from the orders, so a replay, an edited order or a cancel can never leave them stale.
Cancelled orders don't count, as everywhere else.
"""

import base64
import binascii
import hashlib
import hmac
from datetime import date, datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import BigInteger, Select, func, literal, select, text, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import Problem
from app.config import settings
from app.orders.models import Customer, Order, OrderItem

MIN_PHONE_DIGITS = 7
SORTS = {"last_order": "last_order_at", "orders": "orders", "spend": "spend_cents"}


def _key() -> bytes:
    if settings.customer_hash_key:
        return settings.customer_hash_key.encode()
    return hmac.new(settings.jwt_secret.encode(), b"dineos:customer-hash", hashlib.sha256).digest()


def key_hash(kind: str, value: str) -> str:
    """Hex HMAC-SHA256 of "<kind>:<value>"; the kind keeps a phone and a platform id apart.
    ponytail: the restaurant isn't in the message, so the same phone has the same hash in two
    restaurants. Rows are per tenant (RLS), so the app can't link them; an owner-role reader
    could. Add the tenant id here if that ever matters."""
    return hmac.new(_key(), f"{kind}:{value}".encode(), hashlib.sha256).hexdigest()


def display_name(full: str | None) -> str | None:
    """ "Priya Anne Sharma" -> "Priya S."; one word stays as it is; nothing -> None."""
    parts = (full or "").split()
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0][:30]
    return f"{parts[0][:30]} {parts[-1][0].upper()}."


def _digits(phone: str | None) -> str:
    """The digits of a phone number, without a leading US country code, so "+1 555 010 4417"
    and "555-010-4417" are one person. ponytail: only +1 is known; another country code typed
    sometimes and not others would split one person in two. Normalise per country if needed."""
    digits = "".join(c for c in phone or "" if c.isdigit())
    return digits[1:] if len(digits) == 11 and digits.startswith("1") else digits


def phone_customer(phone: str | None, name: str | None = None) -> dict[str, str | None] | None:
    """The customer a pickup order's phone number identifies, or None if it isn't one."""
    digits = _digits(phone)
    if len(digits) < MIN_PHONE_DIGITS:
        return None
    return {"key": key_hash("phone", digits), "name": display_name(name), "last4": digits[-4:]}


def platform_customer(
    platform: str, customer_id: str | None, name: str | None = None
) -> dict[str, str | None] | None:
    if not customer_id:
        return None
    return {"key": key_hash(platform, customer_id), "name": display_name(name), "last4": None}


async def upsert(session: AsyncSession, customer: dict[str, Any]) -> UUID:
    """Find or create the customer an order payload names. Safe under concurrency (the
    unique key decides) and when run twice. A later order's name wins; a missing one never
    erases a known name."""
    stmt = pg_insert(Customer).values(
        key_hash=bytes.fromhex(customer["key"]),
        name=customer.get("name"),
        phone_last4=customer.get("last4"),
    )
    upsert_stmt = stmt.on_conflict_do_update(
        index_elements=["tenant_id", "key_hash"],
        set_={
            "name": func.coalesce(stmt.excluded.name, Customer.name),
            "phone_last4": func.coalesce(stmt.excluded.phone_last4, Customer.phone_last4),
            "updated_at": func.now(),
        },
    ).returning(Customer.id)
    customer_id: UUID = (await session.execute(upsert_stmt)).scalar_one()
    return customer_id


def _totals() -> Select[UUID | None, int, int, datetime, datetime]:
    """One row per customer with at least one counted order."""
    return (
        select(
            Order.customer_id,
            func.count().label("orders"),
            func.sum(Order.total_cents).cast(BigInteger).label("spend_cents"),
            func.min(Order.placed_at).label("first_order_at"),
            func.max(Order.placed_at).label("last_order_at"),
        )
        .where(Order.customer_id.is_not(None), Order.status != "cancelled")
        .group_by(Order.customer_id)
    )


def _avg(spend: int, orders: int) -> int:
    return (spend + orders // 2) // orders if orders else 0


def _encode(value: Any, customer_id: UUID) -> str:
    raw = f"{value.isoformat() if isinstance(value, datetime) else value}|{customer_id}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def _decode(cursor: str, sort: str) -> tuple[Any, UUID]:
    try:
        raw, _, cid = base64.urlsafe_b64decode(cursor.encode()).decode().partition("|")
        value = datetime.fromisoformat(raw) if sort == "last_order" else int(raw)
        # A value Postgres can't bind (a naive time, beyond bigint) is a bad cursor, not a 500.
        ok = value.tzinfo is not None if isinstance(value, datetime) else abs(value) < 2**63
        if not ok:
            raise ValueError("out of range")
        return value, UUID(cid)
    except (binascii.Error, ValueError):
        raise Problem(422, "Invalid cursor.") from None


async def list_customers(
    session: AsyncSession, sort: str, q: str | None, cursor: str | None, limit: int
) -> dict[str, Any]:
    """Customers with a counted order, biggest first by `sort`. Keyset pages on (sort value,
    id), never offset, so a page boundary can't skip or repeat a customer."""
    totals = _totals().subquery("t")
    order_col = totals.c[SORTS[sort]]
    stmt = select(
        Customer.id,
        Customer.name,
        Customer.phone_last4,
        totals.c.orders,
        totals.c.spend_cents,
        totals.c.first_order_at,
        totals.c.last_order_at,
    ).join(totals, totals.c.customer_id == Customer.id)
    if q and q.strip():
        stmt = stmt.where(Customer.name.icontains(q.strip(), autoescape=True))
    if cursor:
        value, cid = _decode(cursor, sort)
        stmt = stmt.where(
            tuple_(order_col, Customer.id)
            < tuple_(literal(value, order_col.type), literal(cid, Customer.id.type))
        )
    stmt = stmt.order_by(order_col.desc(), Customer.id.desc()).limit(limit + 1)
    rows = (await session.execute(stmt)).mappings().all()
    page = rows[:limit]
    items = [{**r, "avg_ticket_cents": _avg(r["spend_cents"], r["orders"])} for r in page]
    more = len(rows) > limit
    return {
        "items": items,
        "next_cursor": _encode(page[-1][SORTS[sort]], page[-1]["id"]) if more else None,
    }


async def customer_detail(session: AsyncSession, customer_id: UUID) -> dict[str, Any] | None:
    customer = await session.get(Customer, customer_id)
    if customer is None:
        return None
    counted = (Order.customer_id == customer_id, Order.status != "cancelled")
    # No row = no counted order (every order cancelled): zeros, not an error.
    totals: dict[str, Any] = dict(
        (await session.execute(_totals().where(Order.customer_id == customer_id)))
        .mappings()
        .one_or_none()
        or {"orders": 0, "spend_cents": 0, "first_order_at": None, "last_order_at": None}
    )
    recent = await session.scalars(
        select(Order)
        .where(Order.customer_id == customer_id)
        .order_by(Order.placed_at.desc(), Order.id)
        .limit(50)
    )
    dishes = (
        await session.execute(
            select(
                func.min(OrderItem.name).label("name"),
                func.sum(OrderItem.quantity).label("quantity"),
                func.sum(OrderItem.line_total_cents).cast(BigInteger).label("sales_cents"),
            )
            .join(Order, Order.id == OrderItem.order_id)
            .where(*counted)
            .group_by(func.lower(OrderItem.name))  # the menu match ignores case, so does this
            .order_by(func.sum(OrderItem.quantity).desc(), func.lower(OrderItem.name))
            .limit(5)
        )
    ).mappings()
    channels = (
        await session.execute(
            select(
                Order.channel,
                func.count().label("orders"),
                func.sum(Order.total_cents).cast(BigInteger).label("spend_cents"),
            )
            .where(*counted)
            .group_by(Order.channel)
            .order_by(func.count().desc(), Order.channel)
        )
    ).mappings()
    spend, count = int(totals["spend_cents"] or 0), int(totals["orders"])
    return {
        "id": customer.id,
        "name": customer.name,
        "phone_last4": customer.phone_last4,
        "orders": count,
        "spend_cents": spend,
        "avg_ticket_cents": _avg(spend, count),
        "first_order_at": totals["first_order_at"],
        "last_order_at": totals["last_order_at"],
        "recent_orders": list(recent),
        "top_dishes": [dict(d) for d in dishes],
        "channels": [dict(c) for c in channels],
    }


async def customer_report(session: AsyncSession, first: date, last: date) -> dict[str, Any]:
    """Repeat rate and new-vs-returning per week, for orders on local days [first, last].

    Repeat rate = customers with 2+ orders in the window / customers with any order in it.
    A customer is "new" in the week of their first order ever (not just in the window) and
    "returning" in every later week they order. Only identified orders count: the report
    says how many of the window's orders that is, so a low coverage is visible, not hidden."""
    tz = (await session.scalar(text("SELECT timezone FROM tenants"))) or "UTC"
    start = datetime.combine(first, time.min, ZoneInfo(tz))
    end = datetime.combine(last + timedelta(days=1), time.min, ZoneInfo(tz))
    args = {"s": start, "e": end, "tz": tz}
    counts = (
        await session.execute(
            text(
                "WITH w AS (SELECT customer_id FROM orders WHERE status <> 'cancelled'"
                "  AND placed_at >= :s AND placed_at < :e),"
                " per AS (SELECT customer_id, count(*) AS n FROM w"
                "  WHERE customer_id IS NOT NULL GROUP BY customer_id)"
                " SELECT (SELECT count(*) FROM w) AS orders,"
                "  (SELECT coalesce(sum(n), 0) FROM per) AS identified_orders,"
                "  (SELECT count(*) FROM per) AS customers,"
                "  (SELECT count(*) FROM per WHERE n >= 2) AS repeat_customers"
            ),
            args,
        )
    ).one()
    weekly = (
        await session.execute(
            text(
                "WITH o AS (SELECT DISTINCT customer_id,"
                "   date_trunc('week', placed_at AT TIME ZONE :tz)::date AS week"
                "  FROM orders WHERE customer_id IS NOT NULL AND status <> 'cancelled'"
                "   AND placed_at >= :s AND placed_at < :e),"
                " f AS (SELECT customer_id,"
                "   date_trunc('week', min(placed_at) AT TIME ZONE :tz)::date AS week"
                "  FROM orders WHERE customer_id IS NOT NULL AND status <> 'cancelled'"
                "  GROUP BY customer_id)"
                " SELECT o.week, count(*) FILTER (WHERE f.week = o.week) AS new_customers,"
                "  count(*) FILTER (WHERE f.week < o.week) AS returning_customers"
                " FROM o JOIN f USING (customer_id) GROUP BY o.week"
            ),
            args,
        )
    ).all()
    by_week = {w.week: (w.new_customers, w.returning_customers) for w in weekly}
    weeks = []
    monday = first - timedelta(days=first.weekday())
    while monday <= last:
        new, returning = by_week.get(monday, (0, 0))
        weeks.append({"week_start": monday, "new_customers": new, "returning_customers": returning})
        monday += timedelta(days=7)
    return {
        "orders": counts.orders,
        "identified_orders": int(counts.identified_orders),
        "customers": counts.customers,
        "repeat_customers": counts.repeat_customers,
        "repeat_rate": counts.repeat_customers / counts.customers if counts.customers else None,
        "weeks": weeks,
    }
