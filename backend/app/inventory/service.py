"""Public interface of the inventory module. Other modules import only this file."""

import math
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, insert, select, text
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app import jobs, money, storage
from app.alerts import service as alerts
from app.api import Problem
from app.inventory.models import Ingredient, IngredientPrice, StockMovement, Supplier


async def latest_unit_costs(
    session: AsyncSession, as_of: datetime | None = None
) -> dict[UUID, Decimal]:
    """Cents per base unit for every priced ingredient, from its latest price by observed_at
    (not insertion order: a backdated receipt entered today must not become "current").
    With as_of, the price that was current at that moment: prices are append-only, so the
    past is a filter, not a second table."""
    p = IngredientPrice
    stmt = (
        select(p.ingredient_id, p.pack_price_cents, p.pack_qty)
        .ext(distinct_on(p.ingredient_id))  # first row per ingredient, in ORDER BY order
        .order_by(p.ingredient_id, p.observed_at.desc(), p.id.desc())
    )
    if as_of is not None:
        stmt = stmt.where(p.observed_at <= as_of)
    return {ing: Decimal(cents) / qty for ing, cents, qty in await session.execute(stmt)}


async def ingredient_labels(session: AsyncSession) -> dict[UUID, tuple[str, str]]:
    """Ingredient id -> (name, base unit), for reports that name ingredients."""
    rows = await session.execute(select(Ingredient.id, Ingredient.name, Ingredient.base_unit))
    return {ingredient_id: (name, unit) for ingredient_id, name, unit in rows}


async def record_price(
    session: AsyncSession,
    ingredient_id: UUID,
    supplier_id: UUID | None,
    pack_qty: Decimal,
    pack_price_cents: int,
    observed_at: datetime,
) -> Decimal | None:
    """Append a price observation (e.g. from a confirmed receipt). The composite FKs reject
    an ingredient or supplier from another tenant.

    Returns the unit cost this observation replaces as the current one, or None if there was
    no earlier price or a newer one already exists (a backdated receipt changes history, not
    today's cost, so there is nothing to tell the owner)."""
    p = IngredientPrice
    current = (
        await session.execute(
            select(p.pack_price_cents, p.pack_qty, p.observed_at)
            .where(p.ingredient_id == ingredient_id)
            .order_by(p.observed_at.desc(), p.id.desc())
            .limit(1)
        )
    ).one_or_none()
    await session.execute(
        insert(IngredientPrice).values(
            ingredient_id=ingredient_id,
            supplier_id=supplier_id,
            pack_qty=pack_qty,
            pack_price_cents=pack_price_cents,
            observed_at=observed_at,
        )
    )
    if current is None or current.observed_at > observed_at:
        return None
    replaced: Decimal = Decimal(current.pack_price_cents) / current.pack_qty
    return replaced


# --- Stock ---------------------------------------------------------------------------------
# On hand is computed, never stored: the latest count at or before the moment is the anchor,
# plus every other movement after it. A count is the physical truth, so a movement from before
# it that syncs late (an offline phone) is already inside it and is not added twice.
# The scan per ingredient is bounded by its last count (test_stock_scan_is_bounded): `a.since`
# is a plain column of its own subquery (OFFSET 0 keeps it from being inlined), so the planner
# can use it as an index bound on stock_movements_ingredient_idx. Written inline as
# coalesce(c.occurred_at, ...) it stays a filter under RLS (coalesce is not leakproof) and the
# scan reads the ingredient's whole history. No count and no movement at all = untracked (NULL).
_LEVELS = """
SELECT i.id, i.name, i.base_unit, i.storage_area, i.par_level, i.reorder_point,
    c.occurred_at AS counted_at,
    CASE WHEN c.occurred_at IS NULL AND s.moved IS NULL THEN NULL
    ELSE coalesce(c.counted_qty, 0) + coalesce(s.moved, 0) END AS on_hand
FROM ingredients i
LEFT JOIN LATERAL (
    SELECT counted_qty, occurred_at FROM stock_movements
    WHERE tenant_id = i.tenant_id AND ingredient_id = i.id AND kind = 'count_adjust'
        AND occurred_at <= :at
    ORDER BY occurred_at DESC, id DESC LIMIT 1
) c ON true
CROSS JOIN LATERAL (SELECT coalesce(c.occurred_at, '-infinity'::timestamptz) AS since OFFSET 0) a
LEFT JOIN LATERAL (
    SELECT sum(m.delta) AS moved FROM stock_movements m
    WHERE m.tenant_id = i.tenant_id AND m.ingredient_id = i.id
        AND m.occurred_at > a.since AND m.occurred_at <= :at AND m.kind <> 'count_adjust'
) s ON true
"""


def stock_status(on_hand: Decimal | None, reorder_point: Decimal | None) -> str:
    """untracked (never counted or moved) / out / low (below the reorder point) / ok."""
    if on_hand is None:
        return "untracked"
    if on_hand <= 0:
        return "out"
    if reorder_point is not None and on_hand < reorder_point:
        return "low"
    return "ok"


async def stock_levels(
    session: AsyncSession,
    ingredient_ids: Sequence[UUID] | None = None,
    at: datetime | None = None,
) -> list[dict[str, Any]]:
    """On hand per ingredient at a moment (default now), with par, reorder point and status."""
    sql = _LEVELS
    params: dict[str, Any] = {"at": at or datetime.now(UTC)}
    if ingredient_ids is not None:
        sql += " WHERE i.id = ANY(:ids)"
        params["ids"] = list(ingredient_ids)
    else:  # the listing; asking for an id by name still answers for an archived ingredient
        sql += " WHERE i.archived_at IS NULL"
    rows = await session.execute(text(sql + " ORDER BY i.name"), params)
    return [
        {
            "ingredient_id": r.id,
            "name": r.name,
            "base_unit": r.base_unit,
            "storage_area": r.storage_area,
            "on_hand": r.on_hand,
            "par_level": r.par_level,
            "reorder_point": r.reorder_point,
            "status": stock_status(r.on_hand, r.reorder_point),
            "counted_at": r.counted_at,
        }
        for r in rows
    ]


def order_line(
    on_hand: Decimal, par: Decimal, pack_qty: Decimal | None
) -> tuple[Decimal, int | None, Decimal] | None:
    """What to order to bring stock back up to par: (needed, packs, order_qty), or None when
    at or above par. Suppliers sell whole packs, so a known pack size rounds up to the next
    pack; without one the order is the exact shortfall. Stock below zero (sales recorded past
    the last count) still only needs a full par."""
    needed = par - max(on_hand, Decimal(0))
    if needed <= 0:
        return None
    if pack_qty is None:
        return needed, None, needed
    packs = math.ceil(needed / pack_qty)
    return needed, packs, packs * pack_qty


# Pack size and price per ingredient. With a default supplier only its own prices (or prices
# with no supplier) count: another supplier's pack would misprice the order. With no default
# supplier the latest price from anyone counts, and that price's supplier is the one to order from.
_PACKS = """
SELECT i.id, coalesce(i.default_supplier_id, p.supplier_id) AS supplier_id,
    p.pack_qty, p.pack_price_cents
FROM ingredients i
LEFT JOIN LATERAL (
    SELECT supplier_id, pack_qty, pack_price_cents FROM ingredient_prices
    WHERE ingredient_id = i.id
        AND coalesce(supplier_id = i.default_supplier_id, true)
    ORDER BY coalesce(supplier_id = i.default_supplier_id, false) DESC, observed_at DESC, id DESC
    LIMIT 1
) p ON true
WHERE i.par_level IS NOT NULL AND i.archived_at IS NULL
"""
_ORDER_FIELDS = ("ingredient_id", "name", "base_unit", "status", "on_hand", "par_level")


async def suggested_orders(session: AsyncSession) -> list[dict[str, Any]]:
    """One suggested order per supplier: every low or out ingredient (below its reorder point,
    or empty) topped back up to par in whole packs. Untracked ingredients (never counted) are
    left out: with on hand unknown, any amount would be a guess. Suppliers by name; ingredients
    with no supplier last."""
    packs = {r.id: r for r in await session.execute(text(_PACKS))}
    suppliers = {s.id: s for s in await session.scalars(select(Supplier))}
    orders: dict[UUID | None, list[dict[str, Any]]] = {}
    for level in await stock_levels(session, list(packs)):
        p = packs[level["ingredient_id"]]
        if level["status"] not in ("low", "out") or level["par_level"] is None:
            continue
        line = order_line(level["on_hand"], level["par_level"], p.pack_qty)
        if line is None:
            continue
        needed, n_packs, order_qty = line
        orders.setdefault(p.supplier_id, []).append(
            {
                **{k: level[k] for k in _ORDER_FIELDS},
                "needed": needed,
                "pack_qty": p.pack_qty,
                "pack_price_cents": p.pack_price_cents,
                "packs": n_packs,
                "order_qty": order_qty,
                "cost_cents": None if n_packs is None else n_packs * p.pack_price_cents,
            }
        )
    result = [
        {
            "supplier_id": supplier_id,
            "supplier_name": suppliers[supplier_id].name if supplier_id else None,
            "phone": suppliers[supplier_id].phone if supplier_id else None,
            "lines": lines,
            "cost_cents": sum(line["cost_cents"] or 0 for line in lines),
        }
        for supplier_id, lines in orders.items()
    ]
    return sorted(result, key=lambda o: (o["supplier_name"] is None, o["supplier_name"] or ""))


async def _insert_movements(
    session: AsyncSession, rows: list[dict[str, Any]]
) -> list[StockMovement]:
    """Insert, skipping ids that already exist (a retried sync), and return every row asked
    for, as stored. Queues a low-stock check for the ingredients involved."""
    if not rows:
        return []
    ids = [r["id"] for r in rows]
    # One multi-row VALUES needs the same keys in every row.
    optional = {
        "counted_qty": None,
        "ref_id": None,
        "note": None,
        "reason": None,
        "photo_key": None,
    }
    rows = [{**optional, **r} for r in rows]
    await session.execute(
        pg_insert(StockMovement).values(rows).on_conflict_do_nothing(index_elements=["id"])
    )
    stmt = select(StockMovement).where(StockMovement.id.in_(ids))
    stored = {m.id: m for m in await session.scalars(stmt)}
    if len(stored) != len(set(ids)):
        raise Problem(409, "A movement id is already in use.")  # by another tenant (RLS)
    moved = sorted({str(m.ingredient_id) for m in stored.values()})
    await jobs.enqueue(session, "check_stock", {"ingredient_ids": moved})
    return [stored[i] for i in ids]


async def record_movements(
    session: AsyncSession, movements: Sequence[Mapping[str, Any]]
) -> list[StockMovement]:
    """Append movements (receipt, waste, transfer). Idempotent by id: an id the server already
    has is returned as stored, not added again. Without an id, the server makes one."""
    fresh = iter(await _new_ids(session, sum(1 for m in movements if not m.get("id"))))
    rows = [{**m, "id": m.get("id") or next(fresh)} for m in movements]
    return await _insert_movements(session, rows)


async def record_counts(
    session: AsyncSession, counts: Sequence[Mapping[str, Any]]
) -> list[StockMovement]:
    """A count says "there are N on the shelf at time T". It is stored with the correction it
    made: N minus what the server had on hand at T. A count already stored (same id) keeps the
    delta computed the first time, so a retry gets the same answer."""
    ids = [c["id"] for c in counts]
    # Two people counting rice at once would both compute their delta from the same on-hand and
    # double it. One count per ingredient at a time (sorted, so two batches can't deadlock): the
    # second waits, then reads the first count's result, and on-hand ends at what it counted.
    for ingredient_id in sorted({str(c["ingredient_id"]) for c in counts}):
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended('stock:' || :i, 0))"),
            {"i": ingredient_id},
        )
    known = set(await session.scalars(select(StockMovement.id).where(StockMovement.id.in_(ids))))
    # In time order, each stored before the next is computed: two counts of one item in one
    # batch (an offline phone flushing its queue) chain instead of both using the old on-hand.
    for c in sorted(counts, key=lambda c: c["counted_at"]):
        if c["id"] in known:
            continue
        known.add(c["id"])
        level = await stock_levels(session, [c["ingredient_id"]], at=c["counted_at"])
        if not level:
            raise Problem(422, "Unknown ingredient.")
        await _insert_movements(
            session,
            [
                {
                    "id": c["id"],
                    "ingredient_id": c["ingredient_id"],
                    "kind": "count_adjust",
                    "counted_qty": c["counted_qty"],
                    "delta": c["counted_qty"] - (level[0]["on_hand"] or 0),
                    "occurred_at": c["counted_at"],
                    "note": c.get("note"),
                }
            ],
        )
    stmt = select(StockMovement).where(StockMovement.id.in_(ids))
    stored = {m.id: m for m in await session.scalars(stmt)}
    if len(stored) != len(set(ids)):
        raise Problem(409, "A movement id is already in use.")
    return [stored[i] for i in ids]


async def set_sale_usage(
    session: AsyncSession, order_id: UUID, occurred_at: datetime, usage: Mapping[UUID, Decimal]
) -> None:
    """Make the order's sale_usage movements add up to `usage` (quantities used, positive).
    Posts only the difference from what is already posted, so it converges: a retry posts
    nothing, an edited order posts the change, a cancelled order (empty usage) gives it all
    back. The caller holds the order's lock, so two versions never interleave."""
    stmt = (
        select(StockMovement.ingredient_id, func.sum(StockMovement.delta))
        .where(StockMovement.ref_id == order_id, StockMovement.kind == "sale_usage")
        .group_by(StockMovement.ingredient_id)
    )
    posted: dict[UUID, Decimal] = {i: d for i, d in await session.execute(stmt)}
    changes = {
        ingredient_id: change
        for ingredient_id in sorted(posted.keys() | usage.keys())
        if (change := -usage.get(ingredient_id, Decimal(0)) - posted.get(ingredient_id, Decimal(0)))
    }
    ids = await _new_ids(session, len(changes))
    rows = [
        {
            "id": movement_id,
            "ingredient_id": ingredient_id,
            "kind": "sale_usage",
            "delta": change,
            "occurred_at": occurred_at,
            "ref_id": order_id,
        }
        for movement_id, (ingredient_id, change) in zip(ids, changes.items(), strict=True)
    ]
    await _insert_movements(session, rows)


# --- Waste ---------------------------------------------------------------------------------
# Cost uses the price that was current when the waste happened (not today's), so a retried
# ledger posting and the log always agree, and a later price change doesn't rewrite history.
_WASTE = """
SELECT m.id, m.ingredient_id, i.name AS ingredient_name, i.base_unit, -m.delta AS quantity,
    m.reason, m.note, m.occurred_at, m.photo_key, m.created_at,
    p.pack_price_cents, p.pack_qty
FROM stock_movements m
JOIN ingredients i ON i.id = m.ingredient_id
LEFT JOIN LATERAL (
    SELECT pack_price_cents, pack_qty FROM ingredient_prices
    WHERE ingredient_id = m.ingredient_id AND observed_at <= m.occurred_at
    ORDER BY observed_at DESC, id DESC LIMIT 1
) p ON true
WHERE m.kind = 'waste'
"""


async def waste_entries(
    session: AsyncSession,
    ids: Sequence[UUID] | None = None,
    cursor: UUID | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Waste with its cost in cents (None when the ingredient had no price yet), most recent
    first by when it happened; the cursor is the last id seen.
    photo_key is internal; the router turns it into a short-lived URL."""
    sql = _WASTE
    params: dict[str, Any] = {}
    if ids is not None:
        sql += " AND m.id = ANY(:ids)"
        params["ids"] = list(ids)
    if cursor is not None:
        sql += (
            " AND (m.occurred_at, m.id) <"
            " (SELECT occurred_at, id FROM stock_movements WHERE id = :cursor)"
        )
        params["cursor"] = cursor
    sql += " ORDER BY m.occurred_at DESC, m.id DESC"
    if limit is not None:
        sql += " LIMIT :limit"
        params["limit"] = limit
    rows = (await session.execute(text(sql), params)).mappings()
    return [
        {
            **{k: v for k, v in r.items() if k not in ("pack_price_cents", "pack_qty")},
            "cost_cents": None
            if r["pack_qty"] is None
            else money.cents(r["quantity"] * r["pack_price_cents"] / r["pack_qty"]),
        }
        for r in rows
    ]


async def record_waste(
    session: AsyncSession, tenant_id: str, entries: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Append waste (a negative stock movement with a reason) and queue its ledger posting in
    the same transaction. Idempotent by id: a resent entry returns the stored one."""
    for e in entries:
        if e.get("photo_key") and not storage.is_photo_key(tenant_id, e["photo_key"]):
            raise Problem(422, "photo_key must come from POST /v1/waste/upload-url.")
    rows = [
        {
            "id": e["id"],
            "ingredient_id": e["ingredient_id"],
            "kind": "waste",
            "delta": -e["quantity"],
            "occurred_at": e["occurred_at"],
            "note": e.get("note"),
            "reason": e["reason"],
            "photo_key": e.get("photo_key"),
        }
        for e in entries
    ]
    stored = await _insert_movements(session, rows)
    if any(m.kind != "waste" for m in stored):
        raise Problem(409, "A movement id is already in use.")
    ids = [m.id for m in stored]
    await jobs.enqueue(session, "post_waste", {"movement_ids": [str(i) for i in ids]})
    by_id = {w["id"]: w for w in await waste_entries(session, ids)}
    return [by_id[i] for i in ids]


async def _new_ids(session: AsyncSession, n: int) -> list[UUID]:
    """UUIDv7 ids from Postgres (Python 3.13 has no uuid7), in one round trip."""
    if not n:
        return []
    return list(
        await session.scalars(text("SELECT uuidv7() FROM generate_series(1, :n)"), {"n": n})
    )


@jobs.job("check_stock")
async def check_stock(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Alert once when an ingredient drops below its reorder point. The stock_alerts row is
    the claim: inserting it succeeds once per crossing (also across workers), and it is
    removed when stock is back at or above the reorder point, which re-arms the alert."""
    ids = sorted(UUID(i) for i in payload["ingredient_ids"])
    # Per-ingredient locks (in a fixed order, so two jobs can't deadlock) make read, claim and
    # delete one step: otherwise a "recovered" check could miss an uncommitted claim and leave
    # it behind, silencing the next real drop.
    for ingredient_id in ids:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"check_stock:{ingredient_id}"},
        )
    for level in await stock_levels(session, ids):
        on_hand, reorder = level["on_hand"], level["reorder_point"]
        if on_hand is None or reorder is None or on_hand >= reorder:
            await session.execute(
                text("DELETE FROM stock_alerts WHERE ingredient_id = :i"),
                {"i": level["ingredient_id"]},
            )
            continue
        claimed = await session.scalar(
            text(
                "INSERT INTO stock_alerts (ingredient_id) VALUES (:i)"
                " ON CONFLICT DO NOTHING RETURNING ingredient_id"
            ),
            {"i": level["ingredient_id"]},
        )
        if claimed:
            unit, par = level["base_unit"], level["par_level"]
            await alerts.notify(
                session,
                "low_stock",
                f"{level['name']} {'out' if on_hand <= 0 else 'low'} · reorder",
                f"{_qty(on_hand)} {unit} on hand, reorder point {_qty(reorder)} {unit}"
                + (f", par {_qty(par)} {unit}." if par is not None else "."),
            )


def _qty(q: Decimal) -> str:
    """12000.000 -> 12000, 2.50 -> 2.5"""
    return f"{q.normalize():f}"


async def counted_with_par(session: AsyncSession) -> bool:
    """A first stock count is in, and at least one par level is set."""
    return bool(
        await session.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM stock_movements WHERE kind = 'count_adjust')"
                " AND EXISTS (SELECT 1 FROM ingredients WHERE par_level IS NOT NULL)"
            )
        )
    )
