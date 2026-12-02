"""The first-run checklist: what a new restaurant has done, derived from its data on every read.
Nothing is stored except that the owner closed the card, so the checklist can never disagree
with the data: delete the last receipt and "Scan invoices" is open again."""

from datetime import timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import service as auth
from app.checklists import service as checklists
from app.inventory import service as inventory
from app.ledger import service as ledger
from app.menu import service as menu
from app.orders import service as orders
from app.receipts import service as receipts

# Cost the dishes that make this share of the last four weeks' revenue (the "top 80%").
COSTED_TARGET = 0.8
WINDOW = timedelta(days=28)


async def progress(session: AsyncSession) -> dict[str, Any]:
    state = await auth.onboarding_state(session)
    today = await checklists.local_today(session)
    channels = await orders.sales_channels(session)
    missing_fee = sorted(channels - {"dine_in"} - await ledger.channels_with_fee(session))

    revenue = await ledger.revenue_by_dish(session, today - WINDOW)
    costs = await menu.portion_costs(session)
    total = sum(revenue.values())
    costed = sum(c for m, c in revenue.items() if m is not None and costs.get(m) is not None)
    share = costed / total if total > 0 else None

    unmatched = (
        await orders.unmatched_sales(
            session, checklists.local_midnight(today - WINDOW, await checklists.tenant_tz(session))
        )
        if channels
        else []
    )
    steps = [
        ("basics", bool(state["reviewed"])),
        ("sales", bool(channels) and not missing_fee),
        ("menu", bool(channels) and not unmatched),
        ("costed", share is not None and share >= COSTED_TARGET),
        ("receipts", await receipts.has_confirmed(session)),
        ("team", bool(state["team"])),
        ("count", await inventory.counted_with_par(session)),
    ]
    return {
        "steps": [{"key": key, "done": done} for key, done in steps],
        "done": sum(done for _, done in steps),
        "dismissed": state["onboarding_dismissed_at"] is not None,
        "channels_missing_fee": missing_fee,
        "unmatched_items": len(unmatched),
        "costed_share": share,
    }
