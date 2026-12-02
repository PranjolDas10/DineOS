"""Idempotent sign-up, restaurant settings (PATCH with If-Match, column-level grant), and staff
on the schedule linked to the members who sign in."""

import asyncio
import uuid
from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db import SessionLocal, set_tenant
from tests.test_onboarding import (
    PASSWORD,
    accept,
    bearer,
    claims,
    email,
    invite,
    owner_sql,
    signup,
)

pytestmark = pytest.mark.anyio


def body(who: str, tenant_id: UUID, password: str = PASSWORD) -> dict[str, Any]:
    return {
        "restaurant": "Retry Kitchen",
        "timezone": "America/Chicago",
        "email": who,
        "password": password,
        "tenant_id": str(tenant_id),
    }


async def test_signup_retry_and_double_click_make_one_restaurant(
    client: AsyncClient, created_tenants: list[UUID]
) -> None:
    who, tid = email(), uuid.uuid4()
    created_tenants.append(tid)
    # Double click: two requests at once with a new email and the same id.
    both = await asyncio.gather(
        *(client.post("/v1/auth/signup", json=body(who, tid)) for _ in range(2))
    )
    assert [r.status_code for r in both] == [201, 201]
    assert {claims(r.json())["tid"] for r in both} == {str(tid)}
    # A network retry later: still the same restaurant.
    again = await client.post("/v1/auth/signup", json=body(who, tid))
    assert claims(again.json())["tid"] == str(tid)
    rows = await owner_sql(
        "SELECT count(*) FROM memberships m JOIN users u ON u.id = m.user_id WHERE u.email = :e",
        e=who,
    )
    assert rows[0][0] == 1
    templates = await owner_sql(
        "SELECT count(*) FROM checklist_templates WHERE tenant_id = :t", t=tid
    )
    assert templates[0][0] == 1  # the defaults ran once


async def test_signup_id_of_someone_elses_restaurant_is_refused(
    client: AsyncClient, created_tenants: list[UUID]
) -> None:
    tid = uuid.uuid4()
    created_tenants.append(tid)
    assert (await client.post("/v1/auth/signup", json=body(email(), tid))).status_code == 201
    stranger = await client.post("/v1/auth/signup", json=body(email(), tid))
    assert stranger.status_code == 409


async def test_signup_with_a_taken_email_does_not_confirm_the_account(
    client: AsyncClient, created_tenants: list[UUID]
) -> None:
    who = email()
    await signup(client, created_tenants, who)
    resp = await client.post("/v1/auth/signup", json=body(who, uuid.uuid4(), "not the password"))
    assert resp.status_code == 409
    assert "already exists" not in resp.json()["detail"]


async def test_owner_edits_the_restaurant_with_if_match(
    client: AsyncClient, created_tenants: list[UUID]
) -> None:
    owner = await signup(client, created_tenants, email())
    tid = UUID(claims(owner)["tid"])
    read = await client.get("/v1/restaurant", headers=bearer(owner))
    assert read.json() == {
        "name": "Tandoor House",
        "timezone": "America/Chicago",
        "currency": "CAD",
        "version": 1,
    }
    url, etag = "/v1/restaurant", read.headers["etag"]
    change = {"name": "Tandoor House East", "timezone": "Asia/Kolkata"}
    assert (await client.patch(url, json=change, headers=bearer(owner))).status_code == 428
    done = await client.patch(url, json=change, headers={**bearer(owner), "If-Match": etag})
    assert done.status_code == 200
    assert done.json()["version"] == 2 and done.headers["etag"] == '"2"'
    stale = await client.patch(
        url, json={"currency": "INR"}, headers={**bearer(owner), "If-Match": etag}
    )
    assert stale.status_code == 412
    bad = await client.patch(
        url, json={"timezone": "Mars/Base"}, headers={**bearer(owner), "If-Match": '"2"'}
    )
    assert bad.status_code == 422
    me = (await client.get("/v1/auth/me", headers=bearer(owner))).json()
    assert (me["restaurant"], me["timezone"]) == ("Tandoor House East", "Asia/Kolkata")
    # The day chain was started for "today" in the new zone.
    jobs = await owner_sql(
        "SELECT count(*) FROM jobs WHERE tenant_id = :t AND kind = 'checklist_day'", t=tid
    )
    assert jobs[0][0] >= 1


async def test_only_owners_edit_and_only_those_columns(
    client: AsyncClient, created_tenants: list[UUID]
) -> None:
    owner = await signup(client, created_tenants, email())
    tid = UUID(claims(owner)["tid"])
    manager = (
        await accept(
            client, (await invite(client, bearer(owner), email(), "manager")).json()["token"]
        )
    ).json()
    staff = (
        await accept(client, (await invite(client, bearer(owner), email())).json()["token"])
    ).json()
    headers = {**bearer(manager), "If-Match": '"1"'}
    assert (
        await client.patch("/v1/restaurant", json={"name": "x"}, headers=headers)
    ).status_code == 403
    assert (await client.get("/v1/restaurant", headers=bearer(manager))).status_code == 200
    assert (await client.get("/v1/restaurant", headers=bearer(staff))).status_code == 403
    # The grant is per column: the app role can't move a restaurant's id or creation time.
    with pytest.raises(DBAPIError, match="permission denied"):
        async with SessionLocal() as session, session.begin():
            await set_tenant(session, tid)
            await session.execute(text("UPDATE tenants SET created_at = now()"))


async def test_staff_row_links_to_a_member(
    client: AsyncClient, created_tenants: list[UUID]
) -> None:
    owner = await signup(client, created_tenants, email())
    cook = (
        await accept(client, (await invite(client, bearer(owner), email())).json()["token"])
    ).json()
    cook_id = claims(cook)["sub"]
    elsewhere = await signup(client, created_tenants, email(), "Elsewhere")

    async def staff(user_id: str) -> Any:
        return await client.post(
            "/v1/staff",
            json={"name": "Asha", "hourly_rate_cents": 1800, "user_id": user_id},
            headers=bearer(owner),
        )

    made = await staff(cook_id)
    assert made.status_code == 201 and made.json()["user_id"] == cook_id
    assert (await staff(cook_id)).status_code == 409  # one schedule row per member
    assert (await staff(claims(elsewhere)["sub"])).status_code == 422  # not on this team
    # Removing the member keeps the person on the schedule (their shifts and wages), unlinked.
    await client.delete(f"/v1/auth/members/{cook_id}", headers=bearer(owner))
    row = await client.get(f"/v1/staff/{made.json()['id']}", headers=bearer(owner))
    assert row.json()["user_id"] is None
