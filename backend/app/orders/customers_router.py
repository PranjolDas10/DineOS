from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api import Problem
from app.auth.service import Managers, TenantSession
from app.orders import customers

# Who ordered what and how much they spend: owners and managers only.
router = APIRouter(prefix="/v1", tags=["customers"], dependencies=[Managers])


class CustomerOut(BaseModel):
    id: UUID
    name: str | None = Field(description="First name and last initial, when the channel gave one")
    phone_last4: str | None
    orders: int
    spend_cents: int
    avg_ticket_cents: int
    first_order_at: datetime
    last_order_at: datetime


class CustomerPage(BaseModel):
    items: list[CustomerOut]
    next_cursor: str | None


class CustomerOrder(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    channel: str
    status: str
    placed_at: datetime
    total_cents: int


class CustomerDish(BaseModel):
    name: str
    quantity: Decimal
    sales_cents: int


class CustomerChannel(BaseModel):
    channel: str
    orders: int
    spend_cents: int


class CustomerDetail(BaseModel):
    """Totals and averages leave out cancelled orders; recent_orders (latest 50) shows them."""

    id: UUID
    name: str | None
    phone_last4: str | None
    orders: int
    spend_cents: int
    avg_ticket_cents: int
    first_order_at: datetime | None
    last_order_at: datetime | None
    recent_orders: list[CustomerOrder]
    top_dishes: list[CustomerDish]
    channels: list[CustomerChannel]


class CustomerWeek(BaseModel):
    week_start: date = Field(description="Monday, restaurant time")
    new_customers: int
    returning_customers: int


class CustomerReport(BaseModel):
    orders: int = Field(description="All counted orders in the window")
    identified_orders: int = Field(description="Of those, orders from a known customer")
    customers: int = Field(description="Known customers with an order in the window")
    repeat_customers: int = Field(description="Of those, how many ordered 2+ times in it")
    repeat_rate: float | None = Field(description="repeat_customers / customers; null if none")
    weeks: list[CustomerWeek]


@router.get("/customers", response_model=CustomerPage)
async def list_customers(
    session: TenantSession,
    sort: Literal["last_order", "orders", "spend"] = "last_order",
    q: Annotated[str | None, Query(max_length=100, description="Name contains")] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> Any:
    """Known customers (those a channel could identify), most recent first by default."""
    return await customers.list_customers(session, sort, q, cursor, limit)


@router.get("/customers/{customer_id}", response_model=CustomerDetail)
async def get_customer(customer_id: UUID, session: TenantSession) -> Any:
    found = await customers.customer_detail(session, customer_id)
    if found is None:
        raise Problem(404, "Customer not found.")
    return found


@router.get("/reports/customers", response_model=CustomerReport)
async def customer_report(
    first: Annotated[date, Query(alias="from")],
    last: Annotated[date, Query(alias="to")],
    session: TenantSession,
) -> Any:
    """Repeat rate and new vs returning customers per week, over local days from..to."""
    if not timedelta(0) <= last - first <= timedelta(days=366):
        raise Problem(422, "to must be on or after from, at most 366 days later.")
    return await customers.customer_report(session, first, last)
