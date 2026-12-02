"""Multi-restaurant onboarding: sign-up, memberships + switching, invites, roles."""

import re
import uuid
from typing import Any
from uuid import UUID

import jwt
import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.alerts import service as alerts
from app.auth import service
from app.config import MigrationSettings
from app.db import SessionLocal, set_tenant
from app.main import app
from tests.conftest import MakeTenant, add_user, auth_headers, member_headers

pytestmark = pytest.mark.anyio
PASSWORD = "correct horse battery staple"


def email() -> str:
    return f"onb-{uuid.uuid4().hex[:10]}@example.com"


def claims(tokens: dict[str, Any]) -> dict[str, Any]:
    decoded: dict[str, Any] = jwt.decode(
        tokens["access_token"], options={"verify_signature": False}
    )
    return decoded


def bearer(tokens: dict[str, Any]) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def owner_sql(sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(MigrationSettings().migration_database_url)
    async with engine.begin() as conn:
        result = await conn.execute(text(sql), params)
        rows = list(result) if result.returns_rows else []
    await engine.dispose()
    return rows


async def signup(
    client: AsyncClient, created: list[UUID], who: str, restaurant: str = "Tandoor House"
) -> dict[str, Any]:
    resp = await client.post(
        "/v1/auth/signup",
        json={
            "restaurant": restaurant,
            "timezone": "America/Chicago",
            "currency": "CAD",
            "email": who,
            "password": PASSWORD,
        },
    )
    assert resp.status_code == 201, resp.text
    tokens: dict[str, Any] = resp.json()
    created.append(UUID(claims(tokens)["tid"]))
    return tokens


async def refresh(client: AsyncClient, token: str) -> int:
    return (await client.post("/v1/auth/refresh", json={"refresh_token": token})).status_code


async def switch(client: AsyncClient, token: str, tenant_id: UUID) -> Any:
    return await client.post(
        "/v1/auth/switch", json={"refresh_token": token, "tenant_id": str(tenant_id)}
    )


# --- sign-up ---


async def test_signup_creates_restaurant_owner_and_defaults(
    client: AsyncClient, created_tenants: list[UUID]
) -> None:
    who = email()
    tokens = await signup(client, created_tenants, who)
    assert claims(tokens)["role"] == "owner"
    me = (await client.get("/v1/auth/me", headers=bearer(tokens))).json()
    assert (me["restaurant"], me["timezone"], me["currency"], me["role"], me["email"]) == (
        "Tandoor House",
        "America/Chicago",
        "CAD",
        "owner",
        who,
    )
    assert [m["restaurant"] for m in me["memberships"]] == ["Tandoor House"]
    templates = (await client.get("/v1/checklists/templates", headers=bearer(tokens))).json()
    assert [t["name"] for t in templates["items"]] == ["Closing checklist"]
    # The new owner can sign in with what they chose.
    login = await client.post("/v1/auth/login", json={"email": who, "password": PASSWORD})
    assert login.status_code == 200


async def test_signup_rejects_unknown_timezone(client: AsyncClient) -> None:
    resp = await client.post(
        "/v1/auth/signup",
        json={"restaurant": "X", "timezone": "Mars/Base", "email": email(), "password": PASSWORD},
    )
    assert resp.status_code == 422


async def test_signup_is_atomic(created_tenants: list[UUID], _dispose_pool: None) -> None:
    """A failure after the tenant and user inserts leaves neither behind."""
    who, name = email(), f"Atomic {uuid.uuid4().hex[:6]}"

    async def boom(session: Any) -> None:
        raise RuntimeError("defaults failed")

    with pytest.raises(RuntimeError):
        await service.signup(name, "UTC", "USD", who, PASSWORD, on_create=boom)
    assert await owner_sql("SELECT 1 FROM tenants WHERE name = :n", n=name) == []
    assert await owner_sql("SELECT 1 FROM users WHERE email = :e", e=who) == []


async def test_signup_with_existing_email_needs_its_password(
    client: AsyncClient, created_tenants: list[UUID]
) -> None:
    who = email()
    first = await signup(client, created_tenants, who, "First")
    wrong = await client.post(
        "/v1/auth/signup",
        json={"restaurant": "Hijack", "timezone": "UTC", "email": who, "password": "nope-nope"},
    )
    assert wrong.status_code == 409
    assert await owner_sql("SELECT 1 FROM tenants WHERE name = 'Hijack'") == []
    # Right password: the same account now owns a second restaurant.
    second = await signup(client, created_tenants, who, "Second")
    assert claims(second)["sub"] == claims(first)["sub"]
    me = (await client.get("/v1/auth/me", headers=bearer(second))).json()
    assert [m["restaurant"] for m in me["memberships"]] == ["First", "Second"]


# --- switching ---


async def test_switch_moves_the_session_and_rls_follows(
    client: AsyncClient, created_tenants: list[UUID], make_tenant: MakeTenant
) -> None:
    who = email()
    a = await signup(client, created_tenants, who, "A")
    b = await signup(client, created_tenants, who, "B")
    tenant_a, tenant_b = UUID(claims(a)["tid"]), UUID(claims(b)["tid"])
    made = await client.post("/v1/suppliers", json={"name": "Only in A"}, headers=bearer(a))
    assert made.status_code == 201

    switched = await switch(client, a["refresh_token"], tenant_b)
    assert switched.status_code == 200
    in_b = switched.json()
    assert claims(in_b)["tid"] == str(tenant_b)
    suppliers = (await client.get("/v1/suppliers", headers=bearer(in_b))).json()
    assert suppliers["items"] == []  # A's rows are invisible from B
    gone = await client.get(f"/v1/suppliers/{made.json()['id']}", headers=bearer(in_b))
    assert gone.status_code == 404
    # The old pair is spent, the new one rotates normally, and switching back works.
    assert await refresh(client, a["refresh_token"]) == 401
    back = await switch(client, in_b["refresh_token"], tenant_a)
    assert back.status_code == 200
    assert claims(back.json())["tid"] == str(tenant_a)

    # Not a member: 403, and the token was not used up.
    stranger = await switch(client, back.json()["refresh_token"], await make_tenant())
    assert stranger.status_code == 403
    assert await refresh(client, back.json()["refresh_token"]) == 200


async def test_reuse_detection_still_works_across_switch(
    client: AsyncClient, created_tenants: list[UUID]
) -> None:
    who = email()
    await signup(client, created_tenants, who, "A")
    b = await signup(client, created_tenants, who, "B")
    tenant_a = UUID(
        claims(
            (await client.post("/v1/auth/login", json={"email": who, "password": PASSWORD})).json()
        )["tid"]
    )

    # A thief rotates a copied token first; the owner's switch with it is then a reuse.
    stolen = b["refresh_token"]
    thief = await client.post("/v1/auth/refresh", json={"refresh_token": stolen})
    assert thief.status_code == 200
    assert (await switch(client, stolen, tenant_a)).status_code == 401
    assert await refresh(client, thief.json()["refresh_token"]) == 401  # family revoked

    # The other order: the owner switches first, the copied token is dead, the new session lives.
    fresh = (await client.post("/v1/auth/login", json={"email": who, "password": PASSWORD})).json()
    moved = await switch(client, fresh["refresh_token"], UUID(claims(b)["tid"]))
    assert moved.status_code == 200
    assert await refresh(client, fresh["refresh_token"]) == 401
    assert await refresh(client, moved.json()["refresh_token"]) == 200


# --- invites ---


async def invite(
    client: AsyncClient, headers: dict[str, str], who: str, role: str = "staff"
) -> Any:
    return await client.post("/v1/auth/invites", json={"email": who, "role": role}, headers=headers)


async def accept(client: AsyncClient, token: str, password: str = PASSWORD) -> Any:
    return await client.post("/v1/auth/invites/accept", json={"token": token, "password": password})


async def test_invite_new_person_single_use(
    client: AsyncClient, created_tenants: list[UUID]
) -> None:
    owner = await signup(client, created_tenants, email())
    who = email()
    made = await invite(client, bearer(owner), who)
    assert made.status_code == 201
    token = made.json()["token"]
    assert made.json()["url"].endswith(f"/invite/{token}")
    assert [
        i["email"] for i in (await client.get("/v1/auth/invites", headers=bearer(owner))).json()
    ] == [who]

    preview = await client.post("/v1/auth/invites/lookup", json={"token": token})
    assert preview.json() == {
        "restaurant": "Tandoor House",
        "email": who,
        "role": "staff",
        "account_exists": False,
    }
    joined = await accept(client, token)
    assert joined.status_code == 200
    assert (claims(joined.json())["role"], claims(joined.json())["tid"]) == (
        "staff",
        claims(owner)["tid"],
    )
    assert (await accept(client, token)).status_code == 410  # works once
    assert (await client.get("/v1/auth/invites", headers=bearer(owner))).json() == []
    team = (await client.get("/v1/auth/members", headers=bearer(owner))).json()
    assert sorted(m["role"] for m in team) == ["owner", "staff"]
    # Only the hash is stored.
    stored = await owner_sql("SELECT token_hash FROM invites WHERE email = :e", e=who)
    assert token.encode() not in bytes(stored[0][0])


async def test_invite_expired_or_revoked_is_gone(
    client: AsyncClient, created_tenants: list[UUID]
) -> None:
    owner = await signup(client, created_tenants, email())
    expired = (await invite(client, bearer(owner), email())).json()
    await owner_sql(
        "UPDATE invites SET expires_at = now() - interval '1 second' WHERE id = :i",
        i=expired["id"],
    )
    assert (await accept(client, expired["token"])).status_code == 410
    revoked = (await invite(client, bearer(owner), email())).json()
    resp = await client.delete(f"/v1/auth/invites/{revoked['id']}", headers=bearer(owner))
    assert resp.status_code == 204
    assert (await accept(client, revoked["token"])).status_code == 410
    lookup = await client.post("/v1/auth/invites/lookup", json={"token": revoked["token"]})
    assert lookup.status_code == 410


async def test_invite_existing_account_needs_its_password(
    client: AsyncClient, created_tenants: list[UUID]
) -> None:
    owner = await signup(client, created_tenants, email(), "Main")
    other_owner = email()
    await signup(client, created_tenants, other_owner, "Elsewhere")
    token = (await invite(client, bearer(owner), other_owner, "manager")).json()["token"]
    preview = (await client.post("/v1/auth/invites/lookup", json={"token": token})).json()
    assert preview["account_exists"] is True
    assert (await accept(client, token, "wrong-password")).status_code == 401
    joined = await accept(client, token)  # the failed try didn't use the invite up
    assert joined.status_code == 200
    me = (await client.get("/v1/auth/me", headers=bearer(joined.json()))).json()
    assert (me["restaurant"], me["role"]) == ("Main", "manager")
    assert sorted(m["restaurant"] for m in me["memberships"]) == ["Elsewhere", "Main"]


async def test_invite_rules(client: AsyncClient, created_tenants: list[UUID]) -> None:
    owner_email = email()
    owner = await signup(client, created_tenants, owner_email)
    tid = UUID(claims(owner)["tid"])
    manager = await member_headers(tid, "manager")
    assert (await invite(client, manager, email(), "owner")).status_code == 403
    assert (await invite(client, manager, email(), "staff")).status_code == 201
    assert (await invite(client, await member_headers(tid, "staff"), email())).status_code == 403
    assert (await invite(client, bearer(owner), owner_email)).status_code == 409


# --- members ---


async def test_owner_manages_roles_and_removal_ends_sessions(
    client: AsyncClient, created_tenants: list[UUID]
) -> None:
    owner = await signup(client, created_tenants, email())
    token = (await invite(client, bearer(owner), email())).json()["token"]
    staff = (await accept(client, token)).json()
    staff_id = claims(staff)["sub"]

    url = f"/v1/auth/members/{staff_id}"
    manager = await member_headers(UUID(claims(owner)["tid"]), "manager")
    assert (await client.patch(url, json={"role": "manager"}, headers=manager)).status_code == 403
    assert (
        await client.patch(url, json={"role": "manager"}, headers=bearer(owner))
    ).status_code == 204
    promoted = await client.post("/v1/auth/refresh", json={"refresh_token": staff["refresh_token"]})
    assert claims(promoted.json())["role"] == "manager"  # the next token carries the new role

    me = f"/v1/auth/members/{claims(owner)['sub']}"
    assert (await client.delete(me, headers=bearer(owner))).status_code == 409
    assert (await client.delete(url, headers=bearer(owner))).status_code == 204
    assert await refresh(client, promoted.json()["refresh_token"]) == 401


# --- roles ---

# Everything staff may call. Any other /v1 route must be guarded (owner or manager): a new
# route fails this test until someone decides which side it belongs on.
STAFF_ROUTES = {
    ("GET", "/v1/alerts"),
    ("GET", "/v1/alerts/unread-count"),
    ("GET", "/v1/shifts/mine"),
    ("POST", "/v1/alerts/{alert_id}/read"),
    ("POST", "/v1/auth/login"),
    ("POST", "/v1/auth/signup"),
    ("POST", "/v1/auth/refresh"),
    ("POST", "/v1/auth/switch"),
    ("POST", "/v1/auth/logout"),
    ("GET", "/v1/auth/me"),
    ("POST", "/v1/auth/invites/lookup"),
    ("POST", "/v1/auth/invites/accept"),
    ("POST", "/v1/auth/password-reset"),
    ("POST", "/v1/auth/password-reset/confirm"),
    ("POST", "/v1/auth/password"),
    ("POST", "/v1/auth/logout-all"),
    ("GET", "/v1/checklists/templates"),
    ("GET", "/v1/checklists/today"),
    ("POST", "/v1/checklists/runs/{run_id}/checks"),
    ("GET", "/v1/checklists/runs"),
    ("POST", "/v1/checklists/upload-url"),
    ("PUT", "/v1/checklists/checks/{check_id}/photo"),
    ("POST", "/v1/devices"),
    ("DELETE", "/v1/devices/{token}"),
    ("GET", "/v1/suppliers"),
    ("GET", "/v1/suppliers/{supplier_id}"),
    ("GET", "/v1/ingredients"),
    ("GET", "/v1/ingredients/{ingredient_id}"),
    ("GET", "/v1/stock"),
    ("POST", "/v1/stock/movements"),
    ("POST", "/v1/stock/counts"),
    ("GET", "/v1/stock/movements"),
    ("POST", "/v1/waste/upload-url"),
    ("POST", "/v1/waste"),
    ("GET", "/v1/waste"),
    ("POST", "/v1/receipts/upload-url"),
    ("POST", "/v1/receipts"),
}


async def test_every_route_is_staff_allowed_or_guarded(
    client: AsyncClient, make_tenant: MakeTenant
) -> None:
    """Call every documented route as staff, with placeholder ids and no body: the guard runs
    before validation, so exactly the routes off the allowlist answer 403."""
    staff = auth_headers(await make_tenant(), "staff")
    paths = {p: ops for p, ops in app.openapi()["paths"].items() if p.startswith("/v1")}
    refused = set()
    for path, ops in paths.items():
        url = re.sub(r"\{[^}]+\}", str(uuid.uuid4()), path)
        for method in ops:
            resp = await client.request(method.upper(), url, headers=staff)
            if resp.status_code == 403:
                refused.add((method.upper(), path))
    every = {(m.upper(), p) for p, ops in paths.items() for m in ops}
    assert every - refused == STAFF_ROUTES


async def test_staff_get_403_on_money_and_settings(
    client: AsyncClient, make_tenant: MakeTenant
) -> None:
    tid = await make_tenant()
    staff, owner = auth_headers(tid, "staff"), auth_headers(tid, "owner")
    for url in (
        "/v1/reports/profit",
        "/v1/channel-fees",
        "/v1/reports/food-cost",
        "/v1/menu-items",
        "/v1/orders",
        "/v1/staff",
        "/v1/integrations",
        "/v1/auth/members",
        "/v1/auth/invites",
        "/v1/receipts",
    ):
        assert (await client.get(url, headers=staff)).status_code == 403, url
        assert (await client.get(url, headers=owner)).status_code != 403, url
    for url in ("/v1/stock", "/v1/checklists/today", "/v1/waste", "/v1/alerts"):
        assert (await client.get(url, headers=staff)).status_code == 200, url


async def test_staff_dont_see_price_alerts(client: AsyncClient, make_tenant: MakeTenant) -> None:
    tid = await make_tenant()
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tid)
        await alerts.notify(session, "price_change", "Butter is up 19%", "...")
        await alerts.notify(session, "low_stock", "Tomatoes low", "...")
    kinds = {
        role: [
            a["kind"]
            for a in (await client.get("/v1/alerts", headers=auth_headers(tid, role))).json()[
                "items"
            ]
        ]
        for role in ("staff", "manager")
    }
    assert kinds == {"staff": ["low_stock"], "manager": ["low_stock", "price_change"]}
    # The layout badge counts with the same rule.
    counts = {
        role: (await client.get("/v1/alerts/unread-count", headers=auth_headers(tid, role))).json()[
            "unread"
        ]
        for role in ("staff", "manager")
    }
    assert counts == {"staff": 1, "manager": 2}


async def test_removed_from_every_restaurant_cannot_sign_in(
    client: AsyncClient, make_tenant: MakeTenant
) -> None:
    who = email()
    tid = await make_tenant()
    await add_user(tid, who, service.hash_password(PASSWORD), "staff")
    await owner_sql("DELETE FROM memberships WHERE tenant_id = :t", t=tid)
    resp = await client.post("/v1/auth/login", json={"email": who, "password": PASSWORD})
    assert resp.status_code == 403
