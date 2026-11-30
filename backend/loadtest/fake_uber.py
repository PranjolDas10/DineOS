"""Stand-in for the Uber Eats API during the load test (never in production or CI).

The worker's Uber adapter (app/integrations/uber_eats.py) fetches an order's current state
after each webhook. The load generator writes that state to Redis (db 2) before it sends the
webhook, and this app serves it back, so the real webhook -> sync job -> fetch -> ingest path
runs end to end with no Uber account.

    uvicorn loadtest.fake_uber:app --port 9000
"""

import os

import redis.asyncio as redis
from fastapi import FastAPI, Response

STATE_DB_URL = os.environ.get("FAKE_UBER_REDIS_URL", "redis://redis:6379/2")

app = FastAPI()
store = redis.Redis.from_url(STATE_DB_URL)


def state_key(order_id: str) -> str:
    return f"fakeuber:{order_id}"


@app.post("/oauth/token")
async def token() -> dict[str, object]:
    return {"access_token": "loadtest", "expires_in": 3600}


@app.get("/v2/eats/order/{order_id}")
async def get_order(order_id: str) -> Response:
    body = await store.get(state_key(order_id))
    if body is None:
        return Response(status_code=404)
    return Response(content=body, media_type="application/json")


@app.post("/v1/eats/orders/{order_id}/accept_pos_order", status_code=204)
async def accept(order_id: str) -> Response:
    # Accepting doesn't change anything the inbox reads (only CANCELED does), so no state.
    return Response(status_code=204)
