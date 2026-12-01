"""Pickup orders from the restaurant's own website or phone system (our contract, not a
platform's). The sender posts the whole order each time it changes, with a version number
that goes up by at least one per change:

    POST /v1/webhooks/pickup/{tenant_id}
    X-DineOS-Signature: <lowercase hex HMAC-SHA256 of the raw body, keyed with the secret>
    {"order_id": "web-1042", "version": 2, "placed_at": "2026-11-29T18:05:00Z",
     "status": "completed", "tax_cents": 120, "tip_cents": 200,
     "customer": {"name": "Priya Sharma", "phone": "+1 555 010 4417"},
     "items": [{"name": "Butter Chicken", "quantity": 2, "unit_price_cents": 1799}]}

status is "completed" (a sale) or "cancelled". The version makes delivery order irrelevant:
a redelivered or late older version is dropped (orders/service.py ingest).

customer is optional. A phone number makes the order a known customer (see orders/customers.py);
the phone and the full name are reduced to a keyed hash, a first name with last initial and the
last four digits before the order is stored. Without a usable phone the order stays anonymous.
"""

from datetime import UTC
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, Field, StringConstraints, ValidationError

from app.api import Problem
from app.orders import service as orders

SOURCE = "pickup"
CHANNEL = "pickup"


class PickupItem(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    quantity: Decimal = Field(gt=0, max_digits=10, decimal_places=3)
    unit_price_cents: int = Field(ge=0)


class PickupCustomer(BaseModel):
    name: Annotated[str, StringConstraints(max_length=100)] | None = None
    phone: Annotated[str, StringConstraints(max_length=40)] | None = None


class PickupOrder(BaseModel):
    order_id: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    version: int = Field(ge=1, le=2**62)  # stored as bigint
    placed_at: AwareDatetime
    status: Literal["completed", "cancelled"] = "completed"
    tax_cents: int = Field(default=0, ge=0)
    tip_cents: int = Field(default=0, ge=0)
    customer: PickupCustomer | None = None
    items: list[PickupItem] = Field(min_length=1, max_length=200)


def parse(body: bytes) -> PickupOrder:
    try:
        return PickupOrder.model_validate_json(body)
    except ValidationError as exc:
        raise Problem(422, f"Invalid pickup order: {exc.errors(include_url=False)}") from None


def to_order_payload(order: PickupOrder) -> dict[str, Any]:
    """-> the inbox's canonical order payload (see orders/parsing.py Order.payload)."""
    payload: dict[str, Any] = {
        "external_id": order.order_id,
        "channel": CHANNEL,
        "placed_at": order.placed_at.astimezone(UTC).isoformat(),
        "tax_cents": order.tax_cents,
        "tip_cents": order.tip_cents,
        "items": [
            {
                "name": i.name,
                "quantity": str(i.quantity),
                "unit_price_cents": i.unit_price_cents,
                "line_total_cents": int(
                    (i.quantity * i.unit_price_cents).quantize(Decimal(1), ROUND_HALF_UP)
                ),
            }
            for i in order.items
        ],
    }
    if order.customer and (
        known := orders.phone_customer(order.customer.phone, order.customer.name)
    ):
        payload["customer"] = known  # only when identified: anonymous payloads are unchanged
    if order.status == "cancelled":
        payload["status"] = "cancelled"  # only when cancelled: see project() in orders/service.py
    return payload
