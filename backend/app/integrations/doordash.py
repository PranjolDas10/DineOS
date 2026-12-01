"""Adapter for DoorDash Marketplace order webhooks. Off unless DOORDASH_WEBHOOK_SECRET is set.

Verified on developer.doordash.com (2026-11-29, public pages):
- docs/marketplace/how_to/order_integration: new orders arrive as
  {"event": {"type": "OrderCreate", "status": "NEW"}, "order": <Order>}; the order has an
  `id` and `merchant_tip_amount`, among others. Answering 200 confirms the order
  synchronously; a non-2xx is an order failure. The webhook URL is set by DoorDash support.
- docs/drive/how_to/webhooks: DoorDash authenticates webhooks with an Authorization header
  whose value we choose in the portal (Basic Auth option), not an HMAC signature. The order
  page says Marketplace webhooks carry "the same authentication header".

NOT verified (the Order reference is behind Marketplace partner approval): the store id path,
the item layout and whether money is in cents. The guesses below are isolated here, written
against the shape DoorDash's menu API uses (categories -> items, prices in cents), and must
be checked against a real sandbox order before go-live. The order's own timestamp is not
used: the webhook is live, so the time we receive it stands in for placed_at.
"""

from datetime import datetime
from typing import Any

from app.orders import service as orders

SOURCE = "doordash"
CHANNEL = "doordash"  # same channel name the CSV exports use, so reports group them together


def store_id(order: dict[str, Any]) -> str:
    """UNVERIFIED path: the merchant-supplied store id we registered with DoorDash."""
    value = order["store"]["merchant_supplied_id"]
    if not isinstance(value, str) or not value:
        raise ValueError("missing store id")
    return value


def to_order_payload(order: dict[str, Any], received_at: datetime) -> dict[str, Any]:
    """DoorDash order -> the inbox's canonical order payload. Raises on a malformed order."""
    items = []
    for category in order.get("categories") or []:  # UNVERIFIED layout
        for item in category["items"]:
            quantity = int(item["quantity"])
            unit = int(item["price"])  # UNVERIFIED: cents per unit
            items.append(
                {
                    "name": str(item["name"]),
                    "quantity": str(quantity),
                    "unit_price_cents": unit,
                    "line_total_cents": unit * quantity,
                }
            )
    if not items:
        raise ValueError("order has no items")
    payload = {
        "external_id": str(order["id"]),
        "channel": CHANNEL,
        "placed_at": received_at.isoformat(),
        "tax_cents": int(order.get("tax") or 0),  # UNVERIFIED field name
        "tip_cents": int(order.get("merchant_tip_amount") or 0),
        "items": items,
    }
    consumer = order.get("consumer") or {}  # UNVERIFIED path, like the rest of the order
    name = " ".join(str(consumer[k]) for k in ("first_name", "last_name") if consumer.get(k))
    if known := orders.platform_customer(SOURCE, str(consumer.get("id") or ""), name):
        payload["customer"] = known
    return payload
