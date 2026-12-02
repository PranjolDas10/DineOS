from datetime import date, timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import text

from app import jobs
from app.api import Problem
from app.auth.service import Managers, TenantSession
from app.ledger import service

# Money (costs, sales, wages): owners and managers only.
router = APIRouter(prefix="/v1", tags=["ledger"], dependencies=[Managers])
Channel = Annotated[
    str, StringConstraints(strip_whitespace=True, to_lower=True, min_length=1, max_length=40)
]


class ChannelFee(BaseModel):
    channel: str
    commission_bps: int
    fixed_fee_cents: int


class ChannelFeeIn(BaseModel):
    commission_bps: Annotated[int, Field(ge=0, le=10_000, description="30% = 3000")]
    fixed_fee_cents: Annotated[
        int, Field(ge=0, le=100_000, description="Flat charge per order, on top of the commission")
    ] = 0


class ProfitRow(BaseModel):
    revenue_cents: int
    commission_cents: int
    food_cost_cents: int
    gross_profit_cents: int


class ChannelProfit(ProfitRow):
    channel: str
    labor_cents: int
    profit_cents: int


class DishProfit(ProfitRow):
    menu_item_id: UUID | None
    name: str


class DayProfit(ProfitRow):
    date: date
    labor_cents: int
    profit_cents: int
    waste_cents: int = Field(description="Booked waste; not in profit_cents (no channel)")


class ProfitReport(BaseModel):
    channels_missing_fee: list[str]
    labor_cents: int
    waste_cents: int
    sales_with_unknown_food_cost: int
    daily: list[DayProfit]
    channels: list[ChannelProfit]
    dishes: list[DishProfit]


@router.get("/channel-fees", response_model=list[ChannelFee])
async def list_fees(session: TenantSession) -> Any:
    rows = await session.execute(
        text("SELECT channel, commission_bps, fixed_fee_cents FROM channel_fees ORDER BY channel")
    )
    return [dict(r._mapping) for r in rows]


@router.put("/channel-fees/{channel}", response_model=ChannelFee)
async def set_fee(channel: Channel, body: ChannelFeeIn, session: TenantSession) -> Any:
    """Also reposts this channel's past sales at the new fee, in the background (reversal +
    new posting per sale; food cost stays what it was when sold). Saving the same values
    again changes nothing and queues nothing."""
    version = await session.scalar(
        text(
            "INSERT INTO channel_fees (channel, commission_bps, fixed_fee_cents)"
            " VALUES (:c, :b, :f) ON CONFLICT (tenant_id, channel)"
            " DO UPDATE SET commission_bps = excluded.commission_bps,"
            " fixed_fee_cents = excluded.fixed_fee_cents, updated_at = now(),"
            " version = channel_fees.version + 1"
            " WHERE (channel_fees.commission_bps, channel_fees.fixed_fee_cents)"
            " IS DISTINCT FROM (excluded.commission_bps, excluded.fixed_fee_cents)"
            " RETURNING version"
        ),
        {"c": channel, "b": body.commission_bps, "f": body.fixed_fee_cents},
    )
    if version is not None:
        await jobs.enqueue(
            session,
            "repost_channel_fee",
            {"channel": channel, "version": version},
            dedupe_key=f"repost_channel_fee:{channel}:{version}",
        )
    return {"channel": channel, **body.model_dump()}


@router.get("/reports/profit", response_model=ProfitReport)
async def profit(
    first: Annotated[date, Query(alias="from")],
    last: Annotated[date, Query(alias="to")],
    session: TenantSession,
) -> Any:
    if not timedelta(0) <= last - first <= timedelta(days=31):
        raise Problem(422, "to must be on or after from, at most 31 days later.")
    return await service.profit_report(session, first, last)
