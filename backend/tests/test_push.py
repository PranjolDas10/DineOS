"""Push: device registration, the alert -> push job, and the FCM adapter (never the real FCM)."""

import json
import uuid
from typing import Any
from uuid import UUID

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app import jobs
from app.alerts import service as alerts
from app.auth.tokens import issue_access
from app.config import MigrationSettings, settings
from app.db import SessionLocal, set_tenant
from app.push import fcm
from tests.conftest import MakeTenant

pytestmark = pytest.mark.anyio

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
ACCOUNT = {
    "project_id": "dineos-test",
    "client_email": "push@dineos-test.iam.gserviceaccount.com",
    "private_key": KEY.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode(),
}


@pytest.fixture
def push_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "fcm_service_account_json", json.dumps(ACCOUNT))
    fcm._account.cache_clear()
    monkeypatch.setattr(fcm, "_token", None)


async def owner(make_tenant: MakeTenant) -> tuple[UUID, dict[str, str]]:
    """A tenant with a real user row (devices reference users) and that user's bearer header."""
    tenant_id = await make_tenant()
    engine = create_async_engine(MigrationSettings().migration_database_url)
    async with engine.begin() as conn:
        user_id = await conn.scalar(
            text(
                "INSERT INTO users (tenant_id, email, password_hash) VALUES (:t, :e, 'x')"
                " RETURNING id"
            ),
            {"t": tenant_id, "e": f"push-{uuid.uuid4().hex[:8]}@example.com"},
        )
    await engine.dispose()
    return tenant_id, {"Authorization": f"Bearer {issue_access(user_id, tenant_id, 'owner')}"}


async def rows(tenant_id: UUID, sql: str) -> list[Any]:
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant_id)
        return list(await session.execute(text(sql)))


async def notify(tenant_id: UUID, kind: str = "low_stock") -> None:
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant_id)
        await alerts.notify(session, kind, "Tomatoes low · reorder", "2 kg on hand.")


async def test_register_is_an_upsert_and_signout_deletes(
    client: AsyncClient, make_tenant: MakeTenant
) -> None:
    tenant, headers = await owner(make_tenant)
    other, other_headers = await owner(make_tenant)
    for _ in range(2):
        resp = await client.post("/v1/devices", json={"token": "tok-1"}, headers=headers)
        assert resp.status_code == 204, resp.text
    # Same phone token in another restaurant is that restaurant's own row (RLS keeps them apart).
    await client.post("/v1/devices", json={"token": "tok-1"}, headers=other_headers)
    assert [tuple(r) for r in await rows(tenant, "SELECT token, platform FROM devices")] == [
        ("tok-1", "android")
    ]

    assert (await client.delete("/v1/devices/tok-1", headers=headers)).status_code == 204
    assert (await client.delete("/v1/devices/tok-1", headers=headers)).status_code == 204
    assert await rows(tenant, "SELECT 1 FROM devices") == []
    assert len(await rows(other, "SELECT 1 FROM devices")) == 1


async def test_alert_with_push_off_queues_nothing(
    client: AsyncClient, make_tenant: MakeTenant
) -> None:
    tenant, headers = await owner(make_tenant)
    await client.post("/v1/devices", json={"token": "tok-1"}, headers=headers)
    await notify(tenant)
    assert len(await rows(tenant, "SELECT 1 FROM alerts")) == 1
    assert await rows(tenant, "SELECT 1 FROM jobs WHERE kind = 'push_alert'") == []


async def test_alert_pushes_to_every_device_and_drops_dead_tokens(
    client: AsyncClient, make_tenant: MakeTenant, push_on: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant, headers = await owner(make_tenant)
    for token in ("live", "dead"):
        await client.post("/v1/devices", json={"token": token}, headers=headers)
    sent: list[dict[str, Any]] = []

    async def fake_send(message: dict[str, Any]) -> fcm.Outcome:
        sent.append(message)
        return "unregistered" if message["token"] == "dead" else "sent"

    monkeypatch.setattr(fcm, "send", fake_send)
    await notify(tenant)
    while await jobs.run_once(["push_alert"]) is not None:
        pass

    assert sorted(m["token"] for m in sent) == ["dead", "live"]
    alert_id = str((await rows(tenant, "SELECT id FROM alerts"))[0].id)
    live = next(m for m in sent if m["token"] == "live")
    assert live["data"] == {"alert_id": alert_id, "kind": "low_stock", "target": "count"}
    assert live["notification"]["title"] == "Tomatoes low · reorder"
    assert live["android"]["notification"] == {"channel_id": "low_stock", "tag": alert_id}
    assert [r.token for r in await rows(tenant, "SELECT token FROM devices")] == ["live"]


async def test_adapter_signs_a_jwt_caches_the_token_and_maps_errors(
    push_on: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    token_requests: list[dict[str, str]] = []
    unregistered = {"error": {"status": "NOT_FOUND", "details": [{"errorCode": "UNREGISTERED"}]}}
    replies = iter(
        [
            (200, {}),
            (200, {}),
            (404, unregistered),
            (404, {"error": {"status": "NOT_FOUND"}}),
            (400, {}),
            (503, {}),
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url == fcm.TOKEN_URL:
            form = dict(httpx.QueryParams(request.content.decode()))
            token_requests.append(form)
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        assert request.url == "https://fcm.googleapis.com/v1/projects/dineos-test/messages:send"
        assert request.headers["Authorization"] == "Bearer at-1"
        status, body = next(replies)
        return httpx.Response(status, json=body)

    monkeypatch.setattr(
        fcm, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    message = {"token": "t", "notification": {"title": "a", "body": "b"}}
    assert await fcm.send(message) == "sent"
    assert await fcm.send(message) == "sent"
    assert await fcm.send(message) == "unregistered"
    assert await fcm.send(message) == "rejected"  # a 404 without UNREGISTERED: wrong project
    assert await fcm.send(message) == "rejected"
    with pytest.raises(httpx.HTTPStatusError):  # 5xx raises so the job queue retries
        await fcm.send(message)

    assert len(token_requests) == 1  # cached across sends
    form = token_requests[0]
    assert form["grant_type"] == "urn:ietf:params:oauth:grant-type:jwt-bearer"
    claims = jwt.decode(
        form["assertion"], KEY.public_key(), algorithms=["RS256"], audience=fcm.TOKEN_URL
    )
    assert claims["iss"] == ACCOUNT["client_email"]
    assert claims["scope"] == fcm.SCOPE
    assert claims["exp"] - claims["iat"] <= 3600
