"""Customers (CRM-lite): minimal-PII identity, projection, replay, stats, repeat rate, isolation."""

import base64
import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import MigrationSettings
from app.db import SessionLocal, set_tenant
from app.integrations import doordash, pickup
from app.orders import customers, service
from tests.conftest import MakeTenant, auth_headers

pytestmark = pytest.mark.anyio
NY = ZoneInfo("America/New_York")


def person(phone: str, name: str | None = None) -> dict[str, Any]:
    known = customers.phone_customer(phone, name)
    assert known is not None
    return known


def sale(
    external_id: str,
    local: str,
    who: dict[str, Any] | None = None,
    total: int = 2000,
    status: str | None = None,
    channel: str = "pickup",
    dish: str = "Butter Chicken",
) -> dict[str, Any]:
    """An order payload; `local` is New York time like the tenants below."""
    body: dict[str, Any] = {
        "external_id": external_id,
        "channel": channel,
        "placed_at": datetime.fromisoformat(local).replace(tzinfo=NY).astimezone(UTC).isoformat(),
        "tax_cents": 0,
        "tip_cents": 0,
        "items": [
            {
                "name": dish,
                "quantity": "1",
                "unit_price_cents": total,
                "line_total_cents": total,
            }
        ],
    }
    if who:
        body["customer"] = who
    if status:
        body["status"] = status
    return body


async def feed(tenant: UUID, *orders: dict[str, Any]) -> list[str]:
    """Ingest and project like the webhook and the Celery task do. Returns each ingest result."""
    results = []
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant)
        for body in orders:
            results.append(await service.ingest(session, "pickup", body, None))
        await service.project_pending(session)
    return results


@pytest.fixture
async def tenant(make_tenant: MakeTenant) -> UUID:
    tenant_id = await make_tenant()
    owner = create_async_engine(MigrationSettings().migration_database_url)
    async with owner.begin() as conn:
        await conn.execute(
            text("UPDATE tenants SET timezone = 'America/New_York' WHERE id = :t"), {"t": tenant_id}
        )
    await owner.dispose()
    return tenant_id


async def get(client: AsyncClient, tenant: UUID, path: str, **params: Any) -> Any:
    response = await client.get(path, params=params, headers=auth_headers(tenant))
    assert response.status_code == 200, response.text
    return response.json()


# -- identity: pure --------------------------------------------------------------------


def test_identity_holds_a_keyed_hash_a_short_name_and_four_digits_only() -> None:
    a = customers.phone_customer("+1 (555) 010-4417", "Priya Anne Sharma")
    assert a is not None
    assert a["name"] == "Priya S." and a["last4"] == "4417"
    assert a["key"] is not None and len(a["key"]) == 64
    # Formatting and a country code don't make a new person; a different number does.
    assert customers.phone_customer("15550104417") == {**a, "name": None}
    assert customers.phone_customer("555-010-4417") == {**a, "name": None}
    other = customers.phone_customer("+1 555 010 9999")
    assert other is not None and other["key"] != a["key"]
    # Keyed, not a bare hash: an attacker with the database can't confirm a phone number.
    assert a["key"] != hashlib.sha256(b"phone:5550104417").hexdigest()
    assert a["key"] == hmac.new(customers._key(), b"phone:5550104417", "sha256").hexdigest()
    # A platform id and a phone with the same digits are different identities.
    assert customers.platform_customer("doordash", "5550104417") != {**a, "name": None}
    # Nothing to recognise: no phone, a too-short phone, no platform id.
    assert customers.phone_customer(None, "Priya S") is None
    assert customers.phone_customer("12345", None) is None
    assert customers.platform_customer("doordash", "", "Priya S") is None
    assert [customers.display_name(n) for n in ("Priya", "  priya  sharma ", "", None)] == [
        "Priya",
        "priya S.",
        None,
        None,
    ]


def test_pickup_and_doordash_payloads_carry_no_raw_pii() -> None:
    order = pickup.parse(
        json.dumps(
            {
                "order_id": "web-1",
                "version": 1,
                "placed_at": "2026-11-29T18:05:00Z",
                "customer": {"name": "Priya Sharma", "phone": "+1 555 010 4417"},
                "items": [{"name": "Dal", "quantity": 1, "unit_price_cents": 1000}],
            }
        ).encode()
    )
    stored = json.dumps(pickup.to_order_payload(order))
    assert "Sharma" not in stored and "5550104417" not in stored and "555 010" not in stored
    assert pickup.to_order_payload(order)["customer"]["name"] == "Priya S."

    # No phone: the order stays anonymous, whatever name came with it.
    nameless = order.model_copy(update={"customer": pickup.PickupCustomer(name="Priya Sharma")})
    assert "customer" not in pickup.to_order_payload(nameless)

    dd = {
        "id": "dd-1",
        "categories": [{"items": [{"name": "Dal", "quantity": 1, "price": 1000}]}],
        "consumer": {"id": "c-77", "first_name": "Sam", "last_name": "Ortega"},
    }
    got = doordash.to_order_payload(dd, datetime(2026, 11, 29, tzinfo=UTC))["customer"]
    assert got["name"] == "Sam O." and got["last4"] is None
    without = doordash.to_order_payload({**dd, "consumer": {}}, datetime(2026, 11, 29, tzinfo=UTC))
    assert "customer" not in without


# -- projection, dedup, replay ---------------------------------------------------------


async def test_projection_is_idempotent_across_redelivery_reprojection_and_replay(
    client: AsyncClient, tenant: UUID
) -> None:
    ann, bo = person("+1 555 010 0001", "Ann Lee"), person("+1 555 010 0002", "Bo Park")
    batch = [
        sale("o1", "2026-11-03T12:00", ann),
        sale("o2", "2026-11-04T12:00", ann, total=3000),
        sale("o3", "2026-11-04T13:00", bo),
        sale("o4", "2026-11-04T14:00"),  # anonymous
    ]
    assert await feed(tenant, *batch) == ["new"] * 4
    assert await feed(tenant, *batch) == ["duplicate"] * 4  # a re-delivered export or webhook

    async def snapshot() -> Any:
        listed = await get(client, tenant, "/v1/customers", sort="orders")
        return [(c["name"], c["orders"], c["spend_cents"]) for c in listed["items"]]

    expected = [("Ann L.", 2, 5000), ("Bo P.", 1, 2000)]
    assert await snapshot() == expected

    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant)
        # The Celery task run again for events it already applied (at-least-once delivery).
        for event_id in await session.scalars(text("SELECT id FROM order_events")):
            assert await service.project_event(session, event_id) is None
        await service.replay_orders(session, {})  # the backfill: rebuild from the event log
        await service.replay_orders(session, {})
        rows = await session.scalar(text("SELECT count(*) FROM customers"))
        linked = await session.scalar(text("SELECT count(*) FROM orders WHERE customer_id IS NULL"))
    assert (rows, linked) == (2, 1)  # two people, and only the anonymous order has no link
    assert await snapshot() == expected


async def test_a_stale_event_cannot_change_the_customer(client: AsyncClient, tenant: UUID) -> None:
    older, newer = person("+1 555 010 0001", "Ann Lee"), person("+1 555 010 0001", "Ann Smith")
    await feed(tenant, sale("o1", "2026-11-03T12:00", older))
    await feed(tenant, sale("o1", "2026-11-03T12:00", newer, total=2500))
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant)
        first = (
            await session.execute(text("SELECT id, payload FROM order_events ORDER BY id LIMIT 1"))
        ).one()
        # The older version arrives late (a delayed task): refused, and it leaves no trace.
        assert (
            await service.project(session, "pickup", dict(first.payload), first.id, {}) == "stale"
        )
    [c] = (await get(client, tenant, "/v1/customers"))["items"]
    assert (c["name"], c["spend_cents"]) == ("Ann S.", 2500)


async def test_replay_builds_customers_for_orders_projected_before_they_existed(
    client: AsyncClient, tenant: UUID
) -> None:
    """The backfill path: events with a customer whose orders have no link yet."""
    ann = person("+1 555 010 0001", "Ann Lee")
    await feed(tenant, sale("o1", "2026-11-03T12:00", ann), sale("o2", "2026-11-04T12:00", ann))
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant)
        await session.execute(text("UPDATE orders SET customer_id = NULL"))
        await session.execute(text("DELETE FROM customers"))
    assert (await get(client, tenant, "/v1/customers"))["items"] == []
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant)
        await service.replay_orders(session, {})
    [c] = (await get(client, tenant, "/v1/customers"))["items"]
    assert (c["name"], c["orders"], c["phone_last4"]) == ("Ann L.", 2, "0001")


async def test_a_name_is_kept_when_a_later_order_has_none_and_a_new_version_keeps_the_link(
    client: AsyncClient, tenant: UUID
) -> None:
    named, unnamed = person("+1 555 010 0003", "Cy Ng"), person("+1 555 010 0003")
    await feed(tenant, sale("o1", "2026-11-03T12:00", named))
    await feed(tenant, sale("o2", "2026-11-04T12:00", unnamed))
    # Order o1 is corrected by a version that omits the customer: still linked.
    await feed(tenant, sale("o1", "2026-11-03T12:00", None, total=2500))
    [c] = (await get(client, tenant, "/v1/customers"))["items"]
    assert (c["name"], c["orders"], c["spend_cents"]) == ("Cy N.", 2, 4500)


# -- stats ------------------------------------------------------------------------------


async def test_detail_totals_exclude_cancelled_orders_and_show_dishes_and_channels(
    client: AsyncClient, tenant: UUID
) -> None:
    ann = person("+1 555 010 0001", "Ann Lee")
    await feed(
        tenant,
        sale("o1", "2026-11-03T12:00", ann, total=2000, dish="Dal"),
        sale("o2", "2026-11-05T19:00", ann, total=3000, dish="Dal", channel="doordash"),
        sale("o3", "2026-11-07T19:00", ann, total=1000, dish="Naan"),
        sale("o4", "2026-11-08T19:00", ann, total=9900, dish="Lamb", status="cancelled"),
    )
    [listed] = (await get(client, tenant, "/v1/customers"))["items"]
    detail = await get(client, tenant, f"/v1/customers/{listed['id']}")
    assert (detail["orders"], detail["spend_cents"], detail["avg_ticket_cents"]) == (3, 6000, 2000)
    assert detail["first_order_at"] == "2026-11-03T17:00:00Z"
    assert detail["last_order_at"] == "2026-11-08T00:00:00Z"  # o3, 19:00 EST on the 7th
    assert [(d["name"], d["quantity"], d["sales_cents"]) for d in detail["top_dishes"]] == [
        ("Dal", "2", 5000),
        ("Naan", "1", 1000),
    ]  # the cancelled lamb is not a favourite
    assert [(c["channel"], c["orders"], c["spend_cents"]) for c in detail["channels"]] == [
        ("pickup", 2, 3000),
        ("doordash", 1, 3000),
    ]
    # The history still shows the cancelled order, newest first, with its status.
    assert [(o["status"], o["total_cents"]) for o in detail["recent_orders"]] == [
        ("cancelled", 9900),
        ("completed", 1000),
        ("completed", 3000),
        ("completed", 2000),
    ]


async def test_a_customer_with_only_cancelled_orders_is_not_listed(
    client: AsyncClient, tenant: UUID
) -> None:
    ann = person("+1 555 010 0001", "Ann Lee")
    await feed(tenant, sale("o1", "2026-11-03T12:00", ann))
    [listed] = (await get(client, tenant, "/v1/customers"))["items"]
    await feed(tenant, sale("o1", "2026-11-03T12:00", ann, status="cancelled"))
    assert (await get(client, tenant, "/v1/customers"))["items"] == []
    # Still reachable by id (a link, a bookmark): zeros, with the cancelled order in history.
    detail = await get(client, tenant, f"/v1/customers/{listed['id']}")
    assert (detail["orders"], detail["spend_cents"], detail["first_order_at"]) == (0, 0, None)
    assert [o["status"] for o in detail["recent_orders"]] == ["cancelled"]


# -- repeat rate ------------------------------------------------------------------------


async def test_repeat_rate_and_new_vs_returning_weeks(client: AsyncClient, tenant: UUID) -> None:
    a, b, c, d, e = (person(f"+1 555 010 000{n}", f"P{n} Q") for n in range(1, 6))
    await feed(
        tenant,
        sale("a1", "2026-11-03T12:00", a),  # week of Nov 2
        sale("a2", "2026-11-05T12:00", a),
        sale("a3", "2026-11-10T12:00", a),  # week of Nov 9
        sale("b1", "2026-11-11T12:00", b),
        sale("b2", "2026-11-23T00:30", b),  # 00:30 on the 23rd, local: outside the window
        sale("c0", "2026-10-20T12:00", c),  # first order before the window
        sale("c1", "2026-11-16T12:00", c),  # week of Nov 16
        sale("d1", "2026-11-17T12:00", d),
        sale("d2", "2026-11-22T23:30", d),  # last minute of the window, local
        sale("e1", "2026-11-04T12:00", e, status="cancelled"),  # never counted
        sale("x1", "2026-11-04T12:00"),  # anonymous
    )
    report = await get(
        client, tenant, "/v1/reports/customers", **{"from": "2026-11-02", "to": "2026-11-22"}
    )
    # In the window: a (3 orders), b (1), c (1), d (2). Repeat = a and d.
    assert (report["customers"], report["repeat_customers"], report["repeat_rate"]) == (4, 2, 0.5)
    assert (report["orders"], report["identified_orders"]) == (8, 7)  # cancelled e1 not counted
    assert report["weeks"] == [
        {"week_start": "2026-11-02", "new_customers": 1, "returning_customers": 0},  # a
        {"week_start": "2026-11-09", "new_customers": 1, "returning_customers": 1},  # b; a
        {"week_start": "2026-11-16", "new_customers": 1, "returning_customers": 1},  # d; c
    ]

    # No identified orders: no rate (not 0%), and the weeks are still listed.
    empty = await get(
        client, tenant, "/v1/reports/customers", **{"from": "2026-01-05", "to": "2026-01-18"}
    )
    assert (empty["customers"], empty["repeat_rate"], len(empty["weeks"])) == (0, None, 2)
    bad = await client.get(
        "/v1/reports/customers",
        params={"from": "2026-11-22", "to": "2026-11-02"},
        headers=auth_headers(tenant),
    )
    assert bad.status_code == 422


# -- list: sort, search, cursor ---------------------------------------------------------


async def test_list_sorts_searches_and_pages_without_skipping_or_repeating(
    client: AsyncClient, tenant: UUID
) -> None:
    people = {n: person(f"+1 555 010 00{n:02d}", f"Name{n} X") for n in range(1, 8)}
    orders = []
    for n, who in people.items():
        for k in range(n % 3 + 1):  # 1-3 orders each, so every sort has ties
            orders.append(
                sale(f"o{n}-{k}", f"2026-11-{n + 1:02d}T12:00", who, total=1000 * (n % 2 + 1))
            )
    await feed(tenant, *orders)

    for sort in ("last_order", "orders", "spend"):
        everything = (await get(client, tenant, "/v1/customers", sort=sort))["items"]
        assert len(everything) == 7
        key = {"last_order": "last_order_at", "orders": "orders", "spend": "spend_cents"}[sort]
        assert [c[key] for c in everything] == sorted((c[key] for c in everything), reverse=True)
        walked, cursor = [], None
        while True:
            params: dict[str, Any] = {"sort": sort, "limit": 2}
            if cursor:
                params["cursor"] = cursor
            page = await get(client, tenant, "/v1/customers", **params)
            walked += [c["id"] for c in page["items"]]
            cursor = page["next_cursor"]
            if cursor is None:
                break
        assert walked == [c["id"] for c in everything]  # same order, none twice, none missed

    found = await get(client, tenant, "/v1/customers", q="name3")
    assert [c["name"] for c in found["items"]] == ["Name3 X."]
    assert (await get(client, tenant, "/v1/customers", q="%"))["items"] == []  # not a wildcard
    for junk in (
        "not-a-cursor",
        base64.urlsafe_b64encode(f"{2**70}|{uuid.uuid4()}".encode()).decode(),  # beyond bigint
    ):
        bad = await client.get(
            "/v1/customers", params={"sort": "orders", "cursor": junk}, headers=auth_headers(tenant)
        )
        assert bad.status_code == 422
    naive = base64.urlsafe_b64encode(f"2026-11-03T12:00:00|{uuid.uuid4()}".encode()).decode()
    got = await client.get("/v1/customers", params={"cursor": naive}, headers=auth_headers(tenant))
    assert got.status_code == 422  # a time with no zone


# -- webhook end to end, and who can see it ---------------------------------------------


async def test_pickup_webhook_creates_the_customer_without_storing_the_phone(
    client: AsyncClient, tenant: UUID
) -> None:
    owner = auth_headers(tenant)
    secret = (
        await client.post("/v1/integrations", json={"provider": "pickup"}, headers=owner)
    ).json()["secret"]

    async def post(version: int, customer: dict[str, str] | None) -> Any:
        body = json.dumps(
            {
                "order_id": "web-1",
                "version": version,
                "placed_at": "2026-11-29T18:05:00Z",
                "tip_cents": version,
                "customer": customer,
                "items": [{"name": "Dal", "quantity": 1, "unit_price_cents": 1000}],
            }
        ).encode()
        sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        return await client.post(
            f"/v1/webhooks/pickup/{tenant}", content=body, headers={"X-DineOS-Signature": sig}
        )

    who = {"name": "Priya Sharma", "phone": "+1 555 010 4417"}
    assert (await post(1, who)).json() == {"result": "new"}
    assert (await post(2, who)).json() == {"result": "updated"}
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant)
        await service.project_pending(session)
        stored = await session.scalar(
            text("SELECT string_agg(payload::text, ' ') FROM order_events")
        )
        stored += str(list(await session.execute(text("SELECT name, phone_last4 FROM customers"))))
    assert "Sharma" not in stored and "5550104417" not in stored and "555 010" not in stored
    [c] = (await get(client, tenant, "/v1/customers"))["items"]
    assert (c["name"], c["phone_last4"], c["orders"]) == ("Priya S.", "4417", 1)


async def test_customers_are_per_restaurant_and_for_managers_only(
    client: AsyncClient, make_tenant: MakeTenant
) -> None:
    mine, theirs = await make_tenant(), await make_tenant()
    same_phone = "+1 555 010 0001"  # the same person orders from both restaurants
    await feed(mine, sale("o1", "2026-11-03T12:00", person(same_phone, "Ann Lee")))
    await feed(theirs, sale("o9", "2026-11-03T12:00", person(same_phone, "Ann Lee")))
    await feed(theirs, sale("o8", "2026-11-04T12:00", person("+1 555 010 0002", "Bo Park")))

    [only] = (await get(client, mine, "/v1/customers"))["items"]
    assert only["orders"] == 1
    assert len((await get(client, theirs, "/v1/customers"))["items"]) == 2
    # Their customer id means nothing here (RLS hides the row), and the report counts own only.
    other = (await get(client, theirs, "/v1/customers", q="Bo"))["items"][0]["id"]
    response = await client.get(f"/v1/customers/{other}", headers=auth_headers(mine))
    assert response.status_code == 404
    report = await get(
        client, mine, "/v1/reports/customers", **{"from": "2026-11-01", "to": "2026-11-30"}
    )
    assert report["customers"] == 1
    # Straight at the table with the other restaurant's context: no rows, not an error.
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, mine)
        assert await session.scalar(text("SELECT count(*) FROM customers")) == 1

    staff = auth_headers(mine, "staff")
    for path in ("/v1/customers", f"/v1/customers/{only['id']}"):
        assert (await client.get(path, headers=staff)).status_code == 403
    params = {"from": "2026-11-01", "to": "2026-11-30"}
    assert (
        await client.get("/v1/reports/customers", params=params, headers=staff)
    ).status_code == 403
