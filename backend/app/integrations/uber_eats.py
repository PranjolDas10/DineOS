"""Adapter for the Uber Eats Marketplace API. The only module that talks to Uber: tests replace
`get_order` and `accept_order`, so CI never calls the real API.

Contract, from developer.uber.com (Eats webhooks guide, orders.notification reference,
GET /v2/eats/order/{order_id}):
- Webhooks carry an X-Uber-Signature header: lowercase hex HMAC-SHA256 of the raw body,
  keyed with the app's client secret.
- An order webhook carries only the order id; the order itself is fetched with
  GET /v2/eats/order/{order_id} using a client-credentials token (scope eats.order).
- Money is {"amount": <int, smallest currency unit>, "currency_code": ..}.
- A new order must be accepted within 11.5 minutes or Uber cancels it.
Sandbox-verify before go-live: the tip path and the accept endpoint's body.
"""

import hashlib
import hmac
import time
from typing import Any

import httpx

from app.config import settings

TIMEOUT = httpx.Timeout(10.0)
_token: tuple[str, float] | None = None  # (access token, monotonic expiry)
_client: httpx.AsyncClient | None = None


def verify_signature(body: bytes, signature: str | None, secret: str) -> bool:
    """Constant-time compare, so the check can't leak how much of a forged signature matched."""
    if not signature:
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest().encode()
    # Bytes, not str: compare_digest raises TypeError on a non-ASCII str (a junk header).
    return hmac.compare_digest(expected, signature.strip().lower().encode("latin-1", "replace"))


def _credentials() -> tuple[str, str]:
    if not (settings.uber_eats_client_id and settings.uber_eats_client_secret):
        raise RuntimeError("UBER_EATS_CLIENT_ID / UBER_EATS_CLIENT_SECRET are not set")
    return settings.uber_eats_client_id, settings.uber_eats_client_secret


async def _access_token(client: httpx.AsyncClient) -> str:
    """Client-credentials token, cached until a minute before it expires. ponytail: per
    process; with N workers that is N token requests an hour, well inside Uber's limits."""
    global _token
    if _token and time.monotonic() < _token[1]:
        return _token[0]
    client_id, secret = _credentials()
    resp = await client.post(
        settings.uber_eats_auth_url,
        data={
            "client_id": client_id,
            "client_secret": secret,
            "grant_type": "client_credentials",
            "scope": "eats.order",
        },
    )
    resp.raise_for_status()
    body = resp.json()
    _token = (body["access_token"], time.monotonic() + int(body["expires_in"]) - 60)
    return _token[0]


async def _request(method: str, path: str, json: dict[str, Any] | None = None) -> httpx.Response:
    """Transient failures (network, 429, 5xx) raise, so the job queue retries with backoff."""
    global _client, _token
    if _client is None:
        # One client per process, not per call: building one loads the CA bundle (most of a
        # sync job's time in the load test) and a reused one keeps the connection open.
        # ponytail: bound to the worker's one event loop; per-loop clients if that changes.
        _client = httpx.AsyncClient(base_url=settings.uber_eats_api_url, timeout=TIMEOUT)
    token = await _access_token(_client)
    resp = await _client.request(
        method, path, json=json, headers={"Authorization": f"Bearer {token}"}
    )
    if resp.status_code == 401:  # token revoked early: drop it, the retry gets a new one
        _token = None
    resp.raise_for_status()
    return resp


async def get_order(order_id: str) -> dict[str, Any]:
    order: dict[str, Any] = (await _request("GET", f"/v2/eats/order/{order_id}")).json()
    return order


async def accept_order(order_id: str) -> None:
    await _request(
        "POST", f"/v1/eats/orders/{order_id}/accept_pos_order", json={"reason": "accepted"}
    )


# --- Store provisioning: proving the restaurant controls the store ---
# From developer.uber.com (Authentication guide, Integration activation flows, GET /v1/eats/stores):
# the merchant signs in to Uber (authorization code, scope eats.pos_provisioning); with their
# token, GET /v1/eats/stores lists "all stores authorized to that user", and
# POST /v1/eats/stores/{store_id}/pos_data activates our app for a store, after which Uber sends
# its webhooks to us. Sandbox-verify before go-live: the pos_data body (the guide names the
# fields but gives no example) and whether a store manager (not only an owner) can activate.

PROVISIONING_SCOPE = "eats.pos_provisioning"


def authorize_url(state: str, redirect_uri: str) -> str:
    client_id, _ = _credentials()
    query = httpx.QueryParams(
        client_id=client_id,
        response_type="code",
        redirect_uri=redirect_uri,
        scope=PROVISIONING_SCOPE,
        state=state,
    )
    return f"{settings.uber_eats_authorize_url}?{query}"


async def exchange_code(code: str, redirect_uri: str) -> str:
    """The merchant user's access token for this one connection. Never stored."""
    client_id, secret = _credentials()
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        resp = await client.post(
            settings.uber_eats_auth_url,
            data={
                "client_id": client_id,
                "client_secret": secret,
                "grant_type": "authorization_code",
                "redirect_uri": redirect_uri,
                "code": code,
            },
        )
    resp.raise_for_status()
    token: str = resp.json()["access_token"]
    return token


async def merchant_stores(user_token: str) -> list[str]:
    """Ids of every store the signed-in merchant user can manage (all pages)."""
    stores: list[str] = []
    params: dict[str, str] = {}
    async with httpx.AsyncClient(base_url=settings.uber_eats_api_url, timeout=TIMEOUT) as client:
        while True:
            resp = await client.get(
                "/v1/eats/stores",
                params=params,
                headers={"Authorization": f"Bearer {user_token}"},
            )
            resp.raise_for_status()
            body = resp.json()
            stores += [s["store_id"] for s in body.get("stores") or []]
            if not body.get("next_key"):
                return stores
            params = {"start_key": body["next_key"]}


async def activate_store(user_token: str, store_id: str, partner_store_id: str) -> None:
    """Turns on our app for the store: from now on Uber sends us its order webhooks."""
    async with httpx.AsyncClient(base_url=settings.uber_eats_api_url, timeout=TIMEOUT) as client:
        resp = await client.post(
            f"/v1/eats/stores/{store_id}/pos_data",
            json={"partner_store_id": partner_store_id, "pos_integration_enabled": True},
            headers={"Authorization": f"Bearer {user_token}"},
        )
    resp.raise_for_status()
