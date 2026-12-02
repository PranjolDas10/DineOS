"""ledger_daily: the books summed per business day. Every posting adds its entries in the same
transaction (ledger.service._post), so reports read a few rows per day instead of every entry.

The ledger stays the truth. Rebuild from it at any time (owner role, all restaurants):
    python -m app.ledger.rollup
One transaction: TRUNCATE locks the table, so postings wait and nothing is counted twice.
"""

import asyncio
from collections import defaultdict
from collections.abc import Sequence
from datetime import date
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.config import MigrationSettings
from app.ledger.posting import Entry

REBUILD = """
INSERT INTO ledger_daily (tenant_id, business_date, channel, account, menu_item_id, amount_cents)
SELECT t.tenant_id, t.business_date, e.channel, e.account, e.menu_item_id, sum(e.amount_cents)
FROM ledger_entries e JOIN ledger_transactions t ON t.id = e.transaction_id
GROUP BY 1, 2, 3, 4, 5
"""


async def add(
    session: AsyncSession, business_date: date, channel: str | None, entries: Sequence[Entry]
) -> None:
    """Add one transaction's entries to its day. Rows are taken in a fixed order, so two
    postings to the same day lock them in the same order and can't deadlock each other."""
    sums: dict[tuple[str, UUID | None], int] = defaultdict(int)
    for e in entries:
        sums[(e.account, e.menu_item_id)] += e.amount_cents
    # ponytail: one hot row per day+channel+account; concurrent postings queue on it until
    # commit. Fine at restaurant volume; shard the row (or roll up in a job) past ~100 posts/s.
    await session.execute(
        text(
            "INSERT INTO ledger_daily (business_date, channel, account, menu_item_id, amount_cents)"
            " VALUES (:d, :ch, :a, :m, :amt)"
            " ON CONFLICT ON CONSTRAINT ledger_daily_key"
            " DO UPDATE SET amount_cents = ledger_daily.amount_cents + excluded.amount_cents"
        ),
        [
            {"d": business_date, "ch": channel, "a": a, "m": m, "amt": amt}
            for (a, m), amt in sorted(sums.items(), key=lambda kv: (kv[0][0], str(kv[0][1])))
        ],
    )


async def rebuild() -> None:
    engine = create_async_engine(MigrationSettings().migration_database_url)
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE ledger_daily"))
        await conn.execute(text(REBUILD))
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(rebuild())
