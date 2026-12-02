"""Profitability ledger: posts every order version as a balanced, append-only transaction and
reports profit by channel and by dish."""

from collections import defaultdict
from datetime import date, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app import jobs
from app.inventory import service as inventory
from app.ledger.posting import (
    Entry,
    allocate,
    refee_entries,
    reversal_entries,
    sale_entries,
    waste_entries,
)
from app.menu import service as menu
from app.orders import service as orders
from app.scheduling import service as scheduling


async def _post(
    session: AsyncSession,
    kind: str,
    key: str,
    order_id: UUID | None,
    business_date: date,
    channel: str | None,
    entries: list[Entry],
    food_cost_complete: bool = True,
    reverses_id: UUID | None = None,
) -> None:
    txn_id = await session.scalar(
        text(
            "INSERT INTO ledger_transactions"
            " (kind, idempotency_key, order_id, business_date, reverses_id, food_cost_complete)"
            " VALUES (:k, :key, :o, :d, :r, :c) RETURNING id"
        ),
        {
            "k": kind,
            "key": key,
            "o": order_id,
            "d": business_date,
            "r": reverses_id,
            "c": food_cost_complete,
        },
    )
    await session.execute(
        text(
            "INSERT INTO ledger_entries"
            " (transaction_id, account, amount_cents, channel, menu_item_id)"
            " VALUES (:t, :a, :amt, :ch, :m)"
        ),
        [
            {"t": txn_id, "a": e.account, "amt": e.amount_cents, "ch": channel, "m": e.menu_item_id}
            for e in entries
        ],
    )


@jobs.job("post_order")
async def post_order(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Post the order's current version. If an earlier version was posted, reverse it first,
    so the books always net to the latest version. Idempotent by version (event id)."""
    order = await orders.order_for_posting(session, UUID(payload["order_id"]))
    if order is None:
        return
    key = f"sale:{order['event_id']}"
    if await session.scalar(
        text("SELECT 1 FROM ledger_transactions WHERE idempotency_key = :k"), {"k": key}
    ):
        return  # this version is already in the books

    previous = (
        await session.execute(
            text(
                "SELECT s.id, s.business_date, e.channel FROM ledger_transactions s"
                " JOIN ledger_entries e ON e.transaction_id = s.id"
                " WHERE s.order_id = :o AND s.kind = 'sale' AND NOT EXISTS"
                " (SELECT 1 FROM ledger_transactions r WHERE r.reverses_id = s.id)"
                " ORDER BY s.id DESC LIMIT 1"
            ),
            {"o": order["id"]},
        )
    ).one_or_none()
    if previous is not None:
        rows = await session.execute(
            text(
                "SELECT account, amount_cents, menu_item_id FROM ledger_entries"
                " WHERE transaction_id = :t"
            ),
            {"t": previous.id},
        )
        # Dated like the original sale, so that day's profit is corrected in place.
        await _post(
            session,
            "reversal",
            f"reversal:{previous.id}",  # unique: a concurrent job can't reverse it twice
            order["id"],
            previous.business_date,
            previous.channel,
            reversal_entries([Entry(a, amt, m) for a, amt, m in rows]),
            reverses_id=previous.id,
        )

    if order["status"] == "cancelled":
        return  # reversing the last sale is the whole posting: a cancelled order earns nothing

    tz = ZoneInfo(await session.scalar(text("SELECT timezone FROM tenants")))
    fee = (
        await session.execute(
            text("SELECT commission_bps, fixed_fee_cents FROM channel_fees WHERE channel = :c"),
            {"c": order["channel"]},
        )
    ).one_or_none()
    entries, complete = sale_entries(
        order,
        fee.commission_bps if fee else 0,
        await menu.portion_costs(session),
        fee.fixed_fee_cents if fee else 0,
    )
    await _post(
        session,
        "sale",
        key,
        order["id"],
        order["placed_at"].astimezone(tz).date(),
        order["channel"],
        entries,
        food_cost_complete=complete,
    )


@jobs.job("repost_channel_fee")
async def repost_channel_fee(session: AsyncSession, payload: dict[str, Any]) -> None:
    """A channel's fee changed: every sale in that channel still in the books is reversed and
    posted again at the new fee, dated like the original. Idempotent per (sale version, fee
    version) through the transaction keys; a newer fee change has its own job, so this one
    stops if it is stale."""
    channel, version = payload["channel"], int(payload["version"])
    fee = (
        await session.execute(
            text(
                "SELECT commission_bps, fixed_fee_cents, version FROM channel_fees"
                " WHERE channel = :c"
            ),
            {"c": channel},
        )
    ).one_or_none()
    if fee is None or fee.version != version:
        return
    # ponytail: one transaction for the whole channel's history; batch by order id if a
    # restaurant's sales in one channel ever make this job slow.
    live = await session.execute(
        text(
            "SELECT s.id, s.idempotency_key, s.order_id, s.business_date, s.food_cost_complete"
            " FROM ledger_transactions s WHERE s.kind = 'sale'"
            " AND NOT EXISTS (SELECT 1 FROM ledger_transactions r WHERE r.reverses_id = s.id)"
            " AND EXISTS (SELECT 1 FROM ledger_entries e"
            "             WHERE e.transaction_id = s.id AND e.channel = :c)"
        ),
        {"c": channel},
    )
    for txn in live.all():
        event = txn.idempotency_key.split(":")[1]  # sale:<event> or sale:<event>:fee:<version>
        key = f"sale:{event}:fee:{version}"
        if txn.idempotency_key == key:
            continue
        order = await orders.order_for_posting(session, txn.order_id)
        if order is None or str(order["event_id"]) != event:
            continue  # a newer version is waiting for post_order, which uses the new fee
        rows = await session.execute(
            text(
                "SELECT account, amount_cents, menu_item_id FROM ledger_entries"
                " WHERE transaction_id = :t"
            ),
            {"t": txn.id},
        )
        before = [Entry(a, amt, m) for a, amt, m in rows]
        after = refee_entries(
            before, order["subtotal_cents"], fee.commission_bps, fee.fixed_fee_cents
        )

        def same(e: Entry) -> tuple[str, int, str]:
            return (e.account, e.amount_cents, str(e.menu_item_id))

        if sorted(map(same, after)) == sorted(map(same, before)):
            continue  # this sale's fee didn't change
        await _post(
            session,
            "reversal",
            f"reversal:{txn.id}",
            txn.order_id,
            txn.business_date,
            channel,
            reversal_entries(before),
            reverses_id=txn.id,
        )
        await _post(
            session,
            "sale",
            key,
            txn.order_id,
            txn.business_date,
            channel,
            after,
            food_cost_complete=txn.food_cost_complete,
        )


@jobs.job("post_waste")
async def post_waste(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Book thrown-away food as an expense: waste +cost, inventory -cost. No channel, since
    no sale caused it. Idempotent per movement; waste with no known price is not booked
    (its log row shows cost null) rather than guessed."""
    ids = [UUID(i) for i in payload["movement_ids"]]
    tz = ZoneInfo(await session.scalar(text("SELECT timezone FROM tenants")))
    for w in await inventory.waste_entries(session, ids):
        key = f"waste:{w['id']}"
        if not w["cost_cents"] or await session.scalar(
            text("SELECT 1 FROM ledger_transactions WHERE idempotency_key = :k"), {"k": key}
        ):
            continue
        cost = w["cost_cents"]
        day = w["occurred_at"].astimezone(tz).date()
        await _post(session, "waste", key, None, day, None, waste_entries(cost))


async def profit_report(session: AsyncSession, first: date, last: date) -> dict[str, Any]:
    """Profit by channel and by dish for local business days [first, last].
    Labor comes from the schedule and is allocated to channels by their share of revenue."""
    rows = await session.execute(
        text(
            "SELECT t.business_date, e.channel, e.account, e.menu_item_id,"
            " sum(e.amount_cents) AS cents"
            " FROM ledger_entries e JOIN ledger_transactions t ON t.id = e.transaction_id"
            " WHERE t.business_date BETWEEN :a AND :b"
            " GROUP BY t.business_date, e.channel, e.account, e.menu_item_id"
        ),
        {"a": first, "b": last},
    )
    by_channel: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    by_dish: dict[UUID | None, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    by_day: dict[date, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for day, channel, account, menu_item_id, amount in rows:
        by_day[day][account] += int(amount)
        if channel is None:  # waste: a cost of the day, not of any channel
            continue
        by_channel[channel][account] += int(amount)
        if account in ("revenue", "food_cost"):
            by_dish[menu_item_id][account] += int(amount)

    channels = sorted(by_channel)
    revenue = [-by_channel[c]["revenue"] for c in channels]  # credits are negative
    labor_report = await scheduling.labor_report(session, first, last)
    labor = labor_report["total_labor_cents"]
    labor_by_day = {d["date"]: d["labor_cents"] for d in labor_report["days"]}
    labor_parts = allocate(labor, revenue)
    names = await menu.menu_item_names(session)
    incomplete = await session.scalar(
        text(
            "SELECT count(*) FROM ledger_transactions s WHERE s.kind = 'sale'"
            " AND NOT s.food_cost_complete AND s.business_date BETWEEN :a AND :b"
            " AND NOT EXISTS (SELECT 1 FROM ledger_transactions r WHERE r.reverses_id = s.id)"
        ),
        {"a": first, "b": last},
    )

    def row(rev: int, commission: int, food: int, labor_cents: int | None) -> dict[str, Any]:
        gross = rev - commission - food
        return {
            "revenue_cents": rev,
            "commission_cents": commission,
            "food_cost_cents": food,
            "gross_profit_cents": gross,
            **(
                {"labor_cents": labor_cents, "profit_cents": gross - labor_cents}
                if labor_cents is not None
                else {}
            ),
        }

    fees = set(await session.scalars(text("SELECT channel FROM channel_fees")))
    return {
        # Delivery channels with sales here but no fee set: their commission counts as 0 until
        # one is set (then past sales are reposted). Dine-in has no platform fee.
        "channels_missing_fee": [c for c in channels if c != "dine_in" and c not in fees],
        "labor_cents": labor,
        "waste_cents": sum(d["waste"] for d in by_day.values()),
        "sales_with_unknown_food_cost": incomplete,
        # Every day in the range, quiet days included, so a chart has no gaps.
        "daily": [
            {
                "date": day,
                **row(
                    -by_day[day]["revenue"],
                    by_day[day]["platform_commission"],
                    by_day[day]["food_cost"],
                    labor_by_day.get(day, 0),
                ),
                "waste_cents": by_day[day]["waste"],
            }
            for day in (first + timedelta(days=n) for n in range((last - first).days + 1))
        ],
        "channels": [
            {
                "channel": c,
                **row(rev, by_channel[c]["platform_commission"], by_channel[c]["food_cost"], part),
            }
            for c, rev, part in zip(channels, revenue, labor_parts, strict=True)
        ],
        "dishes": sorted(
            (
                {
                    "menu_item_id": m,
                    "name": names.get(m, "Unmapped items") if m else "Unmapped items",
                    **row(-d["revenue"], 0, d["food_cost"], None),
                }
                for m, d in by_dish.items()
            ),
            key=lambda d: -d["gross_profit_cents"],
        ),
    }


async def revenue_by_dish(session: AsyncSession, since: date) -> dict[UUID | None, int]:
    """Revenue (cents) per menu item from sales still in the books since `since` (None = sold
    items that match no dish)."""
    rows = await session.execute(
        text(
            "SELECT e.menu_item_id, sum(-e.amount_cents) FROM ledger_entries e"
            " JOIN ledger_transactions t ON t.id = e.transaction_id"
            " WHERE e.account = 'revenue' AND t.business_date >= :s GROUP BY e.menu_item_id"
        ),
        {"s": since},
    )
    return {m: int(cents) for m, cents in rows}


async def channels_with_fee(session: AsyncSession) -> set[str]:
    return set(await session.scalars(text("SELECT channel FROM channel_fees")))
