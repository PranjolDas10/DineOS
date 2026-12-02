"""Request bodies are capped before anything reads them (webhooks hash the whole body)."""

from collections.abc import AsyncIterator

import pytest
from httpx import AsyncClient

from app.bodylimit import MAX_BODY_BYTES

pytestmark = pytest.mark.anyio


async def test_oversized_bodies_are_refused(client: AsyncClient) -> None:
    big = b"x" * (MAX_BODY_BYTES + 1)
    resp = await client.post("/v1/webhooks/uber-eats", content=big)
    assert resp.status_code == 413
    assert resp.headers["content-type"] == "application/problem+json"

    async def chunks() -> AsyncIterator[bytes]:  # no Content-Length: counted while it streams
        for _ in range(3):
            yield b"x" * (MAX_BODY_BYTES // 2)

    assert (await client.post("/v1/webhooks/doordash", content=chunks())).status_code == 413
    # Under the cap the route answers as usual (here: DoorDash isn't configured).
    assert (await client.post("/v1/webhooks/doordash", content=b"{}")).status_code == 503
