"""Forgot password, reset links from a manager, change password, sign out everywhere, and the
email adapter they use."""

import asyncio
import re
from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient

from app import mailer
from app.config import settings
from tests.test_onboarding import (
    PASSWORD,
    accept,
    bearer,
    claims,
    email,
    invite,
    owner_sql,
    refresh,
    signup,
)

pytestmark = pytest.mark.anyio
NEW_PASSWORD = "a brand new password"


@pytest.fixture
def outbox(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, str]]:
    """Email on, delivered to this list instead of an SMTP server."""
    sent: list[dict[str, str]] = []

    async def fake_send(to: str, subject: str, body: str) -> bool:
        sent.append({"to": to, "subject": subject, "body": body})
        return True

    monkeypatch.setattr(mailer, "send", fake_send)
    monkeypatch.setattr(mailer, "enabled", lambda: True)
    return sent


def link_token(body: str, kind: str) -> str:
    found = re.search(rf"/{kind}/([\w-]+)", body)
    assert found, body
    return found.group(1)


async def login(client: AsyncClient, who: str, password: str) -> int:
    resp = await client.post("/v1/auth/login", json={"email": who, "password": password})
    return resp.status_code


async def forgot(client: AsyncClient, who: str) -> Any:
    return await client.post("/v1/auth/password-reset", json={"email": who})


async def confirm(client: AsyncClient, token: str, password: str = NEW_PASSWORD) -> Any:
    return await client.post(
        "/v1/auth/password-reset/confirm", json={"token": token, "password": password}
    )


async def test_forgot_password_resets_once_and_signs_out_everywhere(
    client: AsyncClient, created_tenants: list[UUID], outbox: list[dict[str, str]]
) -> None:
    who = email()
    first = await signup(client, created_tenants, who, "First")
    second = await signup(client, created_tenants, who, "Second")  # same account, 2 restaurants

    unknown = await forgot(client, email())
    known = await forgot(client, who.upper())  # emails match case-insensitively
    # Same answer either way: nothing tells which emails have accounts.
    assert (
        (unknown.status_code, unknown.content) == (known.status_code, known.content) == (202, b"")
    )
    assert [m["to"] for m in outbox] == [who.upper()]
    # Addresses go into a To: header: nothing that could add a second recipient.
    assert (await forgot(client, f"Bob <{who}>")).status_code == 422
    token = link_token(outbox[0]["body"], "reset-password")
    assert outbox[0]["body"].startswith("Someone asked")
    assert settings.web_url.rstrip("/") + "/reset-password/" in outbox[0]["body"]

    assert (await confirm(client, token, "short")).status_code == 422
    done = await confirm(client, token)
    assert done.status_code == 200
    assert claims(done.json())["tid"] == claims(first)["tid"]  # signed in to the oldest
    assert (await confirm(client, token)).status_code == 410  # works once
    assert await login(client, who, PASSWORD) == 401
    assert await login(client, who, NEW_PASSWORD) == 200
    # Whoever had the old password is out of both restaurants.
    assert await refresh(client, first["refresh_token"]) == 401
    assert await refresh(client, second["refresh_token"]) == 401
    assert await refresh(client, done.json()["refresh_token"]) == 200
    # Only the hash is stored.
    stored = await owner_sql(
        "SELECT r.token_hash FROM password_resets r JOIN users u ON u.id = r.user_id"
        " WHERE u.email = :e",
        e=who,
    )
    assert token.encode() not in bytes(stored[0][0])


async def test_reset_link_expires_and_a_newer_one_replaces_it(
    client: AsyncClient, created_tenants: list[UUID], outbox: list[dict[str, str]]
) -> None:
    who = email()
    await signup(client, created_tenants, who)
    await forgot(client, who)
    await forgot(client, who)
    older, newer = (link_token(m["body"], "reset-password") for m in outbox)
    assert (await confirm(client, older)).status_code == 410
    await owner_sql(
        "UPDATE password_resets SET expires_at = now() - interval '1 second'"
        " WHERE user_id = (SELECT id FROM users WHERE email = :e) AND used_at IS NULL",
        e=who,
    )
    assert (await confirm(client, newer)).status_code == 410
    assert await login(client, who, PASSWORD) == 200


async def test_reset_requests_are_rate_limited_per_address(
    client: AsyncClient, outbox: list[dict[str, str]]
) -> None:
    who = email()
    codes = [(await forgot(client, who)).status_code for _ in range(4)]
    assert codes == [202, 202, 202, 429]


async def test_member_reset_link_rules(
    client: AsyncClient, created_tenants: list[UUID], outbox: list[dict[str, str]]
) -> None:
    owner = await signup(client, created_tenants, email())
    staff_email, manager_email, roaming_email = email(), email(), email()
    staff = (
        await accept(client, (await invite(client, bearer(owner), staff_email)).json()["token"])
    ).json()
    manager = (
        await accept(
            client, (await invite(client, bearer(owner), manager_email, "manager")).json()["token"]
        )
    ).json()
    # A staff member who also owns another restaurant.
    await signup(client, created_tenants, roaming_email, "Elsewhere")
    await accept(client, (await invite(client, bearer(owner), roaming_email)).json()["token"])
    roaming_id = (await owner_sql("SELECT id FROM users WHERE email = :e", e=roaming_email))[0][0]

    def link(who: dict[str, Any], user_id: Any) -> Any:
        return client.post(f"/v1/auth/members/{user_id}/reset-link", headers=bearer(who))

    assert (await link(staff, claims(owner)["sub"])).status_code == 403  # staff: no Team at all
    assert (await link(manager, claims(owner)["sub"])).status_code == 403  # not above you
    assert (await link(owner, claims(owner)["sub"])).status_code == 409  # yourself: Account
    # A link into an account that opens another restaurant would open that one too.
    assert (await link(owner, roaming_id)).status_code == 409

    made = await link(manager, claims(staff)["sub"])
    assert made.status_code == 200
    assert made.json()["emailed"] is True
    assert outbox[-1]["to"] == staff_email
    token = link_token(made.json()["url"], "reset-password")
    assert (await confirm(client, token)).status_code == 200
    assert await login(client, staff_email, NEW_PASSWORD) == 200
    by = await owner_sql(
        "SELECT created_by FROM password_resets WHERE token_hash IS NOT NULL ORDER BY id DESC"
        " LIMIT 1"
    )
    assert str(by[0][0]) == claims(manager)["sub"]


async def test_member_reset_link_without_email(
    client: AsyncClient, created_tenants: list[UUID]
) -> None:
    owner = await signup(client, created_tenants, email())
    staff = (
        await accept(client, (await invite(client, bearer(owner), email())).json()["token"])
    ).json()
    made = await client.post(
        f"/v1/auth/members/{claims(staff)['sub']}/reset-link", headers=bearer(owner)
    )
    assert made.status_code == 200
    assert made.json()["emailed"] is False  # email off in tests: the owner passes the link on
    assert made.json()["url"].startswith(settings.web_url.rstrip("/") + "/reset-password/")


async def test_change_password_and_sign_out_everywhere(
    client: AsyncClient, created_tenants: list[UUID]
) -> None:
    who = email()
    phone = await signup(client, created_tenants, who)
    laptop = (await client.post("/v1/auth/login", json={"email": who, "password": PASSWORD})).json()

    async def change(current: str) -> Any:
        return await client.post(
            "/v1/auth/password",
            json={"current_password": current, "new_password": NEW_PASSWORD},
            headers=bearer(laptop),
        )

    assert (await change("not it")).status_code == 422
    changed = await change(PASSWORD)
    assert changed.status_code == 200
    assert await refresh(client, phone["refresh_token"]) == 401  # every other session ends
    assert await login(client, who, NEW_PASSWORD) == 200

    kept = changed.json()
    resp = await client.post("/v1/auth/logout-all", headers=bearer(kept))
    assert resp.status_code == 204
    assert await refresh(client, kept["refresh_token"]) == 401


async def test_concurrent_invites_leave_one_pending_link(
    client: AsyncClient, created_tenants: list[UUID], outbox: list[dict[str, str]]
) -> None:
    owner = await signup(client, created_tenants, email())
    who = email()
    made = await asyncio.gather(
        *(invite(client, bearer(owner), who.upper() if i % 2 else who) for i in range(4))
    )
    assert [m.status_code for m in made] == [201] * 4
    assert all(m.json()["emailed"] for m in made)
    pending = (await client.get("/v1/auth/invites", headers=bearer(owner))).json()
    assert len(pending) == 1
    live = [m.json()["token"] for m in made if (await accept_status(client, m.json()["token"]))]
    assert len(live) == 1  # only the last link written works


async def accept_status(client: AsyncClient, token: str) -> bool:
    resp = await client.post("/v1/auth/invites/lookup", json={"token": token})
    return resp.status_code == 200


async def test_mailer_off_and_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "smtp_host", None)
    assert await mailer.send("a@example.com", "s", "b") is False
    # On, but nothing listens there: reported as not sent, never raised.
    monkeypatch.setattr(settings, "smtp_host", "127.0.0.1")
    monkeypatch.setattr(settings, "smtp_port", 1)
    assert await mailer.send("a@example.com", "s", "b") is False
