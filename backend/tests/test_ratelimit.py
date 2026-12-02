"""Rate limits: token bucket in Redis (real Redis, like the real Postgres in other tests)."""

import asyncio
import uuid
from typing import Any

import pytest
from httpx import AsyncClient
from redis.exceptions import ConnectionError as RedisConnectionError

from app import ratelimit
from app.api import Problem
from app.auth.service import hash_password
from app.config import settings
from tests.conftest import MakeTenant, add_user, auth_headers

pytestmark = pytest.mark.anyio


async def test_bucket_allows_a_burst_then_refills(client: AsyncClient) -> None:
    fast = ratelimit.Limit("test", capacity=2, per_second=20)
    key = uuid.uuid4().hex
    await ratelimit.check(fast, key)
    await ratelimit.check(fast, key)
    with pytest.raises(Problem) as denied:
        await ratelimit.check(fast, key)
    assert denied.value.status == 429
    assert denied.value.headers == {"Retry-After": "1"}  # never rounds down to 0
    await asyncio.sleep(0.1)  # 20 tokens/s: about 2 back
    await ratelimit.check(fast, key)


async def test_login_locks_out_an_account_after_five_tries(
    client: AsyncClient, make_tenant: MakeTenant
) -> None:
    tenant_id, email = await make_tenant(), f"owner-{uuid.uuid4().hex[:8]}@example.com"
    await add_user(tenant_id, email, hash_password("right-password"))

    async def login(password: str, who: str = email) -> Any:
        return await client.post("/v1/auth/login", json={"email": who, "password": password})

    assert [(await login("guess")).status_code for _ in range(5)] == [401] * 5
    locked = await login("right-password")  # even the right password waits now
    assert locked.status_code == 429
    assert int(locked.headers["retry-after"]) > 0
    assert locked.headers["content-type"] == "application/problem+json"
    # Same IP, another account: still has its own tries.
    assert (await login("guess", who=email.upper().replace("OWNER", "other"))).status_code == 401


async def test_each_restaurant_has_its_own_bucket(
    client: AsyncClient, make_tenant: MakeTenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ratelimit, "TENANT", ratelimit.Limit("tenant", capacity=3, per_second=0.01))
    busy, quiet = auth_headers(await make_tenant()), auth_headers(await make_tenant())
    codes = [(await client.get("/v1/suppliers", headers=busy)).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    assert (await client.get("/v1/suppliers", headers=quiet)).status_code == 200


async def test_redis_outage_fails_open(
    client: AsyncClient, make_tenant: MakeTenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def down(**_: Any) -> int:
        raise RedisConnectionError("connection refused")

    monkeypatch.setattr(ratelimit, "_BUCKET", down)
    headers = auth_headers(await make_tenant())
    assert (await client.get("/v1/suppliers", headers=headers)).status_code == 200


BFF_SECRET = "test-bff-secret-0123456789abcdef"


def from_browser(ip: str, secret: str = BFF_SECRET) -> dict[str, str]:
    """What the web dashboard's server sends: the browser's IP, vouched for by the secret."""
    return {"X-DineOS-BFF": secret, "X-DineOS-Client-IP": ip}


@pytest.fixture
def bff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "bff_shared_secret", BFF_SECRET)


@pytest.mark.usefixtures("bff")
async def test_a_guesser_locks_out_only_themselves(
    client: AsyncClient, make_tenant: MakeTenant
) -> None:
    """Every browser reaches the API through the web server; the forwarded IP keeps them apart."""
    email = f"owner-{uuid.uuid4().hex[:8]}@example.com"
    await add_user(await make_tenant(), email, hash_password("right-password"))

    async def login(password: str, ip: str) -> int:
        body = {"email": email, "password": password}
        resp = await client.post("/v1/auth/login", json=body, headers=from_browser(ip))
        return resp.status_code

    assert [await login("guess", "203.0.113.9") for _ in range(6)] == [401] * 5 + [429]
    assert await login("right-password", "198.51.100.7") == 200  # the owner, elsewhere


async def test_forwarded_ip_needs_the_secret(
    client: AsyncClient, make_tenant: MakeTenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the right secret the header is ignored: a direct caller can't pick its IP."""
    monkeypatch.setattr(ratelimit, "LOGIN_IP", ratelimit.Limit("login-ip", 2, 0.001))
    email = f"nobody-{uuid.uuid4().hex[:8]}@example.com"
    codes = []
    for i in range(3):
        resp = await client.post(
            "/v1/auth/login",
            json={"email": f"{i}{email}", "password": "x" * 8},
            headers=from_browser(f"192.0.2.{i}", secret="wrong-secret-wrong-secret-wrong"),
        )
        codes.append(resp.status_code)
    assert codes == [401, 401, 429]  # all counted against the one real peer


@pytest.mark.usefixtures("bff")
async def test_known_places_skip_the_account_ceiling(
    client: AsyncClient, make_tenant: MakeTenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Guessing from many IPs hits the account-wide ceiling, but it can't keep the owner out
    of a place they have signed in from before."""
    monkeypatch.setattr(ratelimit, "LOGIN_ACCOUNT", ratelimit.Limit("login-account", 3, 0.001))
    email = f"owner-{uuid.uuid4().hex[:8]}@example.com"
    await add_user(await make_tenant(), email, hash_password("right-password"))

    async def login(password: str, ip: str) -> int:
        body = {"email": email, "password": password}
        resp = await client.post("/v1/auth/login", json=body, headers=from_browser(ip))
        return resp.status_code

    assert await login("right-password", "198.51.100.7") == 200  # home: now a known place
    assert [await login("guess", f"203.0.113.{i}") for i in range(3)] == [401, 401, 429]
    assert await login("right-password", "198.51.100.7") == 200  # still gets in from home
    assert await login("right-password", "192.0.2.50") == 429  # a new place waits
