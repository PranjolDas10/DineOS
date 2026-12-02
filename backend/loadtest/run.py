"""Ingestion load test: fires signed pickup and Uber Eats webhooks at the running stack,
waits for the pipeline to drain, then proves nothing was lost, doubled or left stale.

Runs inside the compose network (infra/loadtest.compose.yml), never in CI:

    docker compose -f infra/docker-compose.yml -f infra/loadtest.compose.yml \
        run --rm loadgen python -m loadtest.run --orders 10000 --clients 64

What it sends, per order (random, seeded):
- pickup: each version POSTed with its HMAC signature; uber: each version written to the fake
  Uber API (loadtest/fake_uber.py), then its webhook POSTed (the worker fetches the state).
- some orders get a second version (an edit) and some end cancelled;
- --dup-rate of deliveries are sent twice, half of those at the same moment;
- --ooo-rate of multi-version orders deliver their last two versions in the wrong order.

What it checks after the drain (any failure -> exit 1): one order row per order sent, each
at its latest version (status, total, item count), every webhook answered 200, pickup "new"
exactly once per order, every ledger transaction balanced, exactly one live sale per
completed order (the latest version's) and none per cancelled one, no failed jobs, outbox,
job queue and Celery queue empty.
"""

import argparse
import asyncio
import hashlib
import hmac
import json
import os
import random
import statistics
import sys
import time
import uuid
from collections import Counter, deque
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
import httpx
import redis.asyncio as redis

# Must match infra/loadtest.compose.yml (UBER_EATS_CLIENT_SECRET of api and worker).
UBER_SECRET = os.environ.get("LOADTEST_UBER_SECRET", "loadtest-uber-secret")
DB_URL = os.environ.get("LOADTEST_DB_URL", "postgresql://dineos:dineos@postgres:5432/dineos")
REDIS_URL = os.environ.get("LOADTEST_REDIS_URL", "redis://redis:6379")
DISHES = [
    ("Butter Chicken", 1799),
    ("Chana Masala", 1399),
    ("Garlic Naan", 399),
    ("Lamb Biryani", 2099),
    ("Mango Lassi", 599),
    ("Samosa", 699),
]
PIPELINE_JOBS = ("sync_uber_eats_order", "post_order", "order_stock")


@dataclass
class Version:
    items: list[tuple[str, int, int]]  # name, quantity, unit price cents
    tax: int
    tip: int
    cancelled: bool

    def total(self) -> int:
        return sum(q * p for _, q, p in self.items) + self.tax + self.tip


@dataclass
class Tenant:
    id: str
    secret: str  # pickup HMAC key
    store_id: str  # Uber store id


@dataclass
class Plan:
    tenant: Tenant
    source: str  # "pickup" or "uber_eats" (order_events.source)
    external_id: str
    placed_at: datetime
    versions: list[Version]
    ooo: bool  # deliver the last two versions in the wrong order


@dataclass
class Stats:
    acks: dict[str, list[float]] = field(default_factory=lambda: {"pickup": [], "uber_eats": []})
    statuses: Counter[str] = field(default_factory=Counter)
    pickup_results: Counter[str] = field(default_factory=Counter)
    pickup_new: Counter[str] = field(default_factory=Counter)  # per order: must stay <= 1
    retries: Counter[str] = field(default_factory=Counter)
    deliveries: int = 0


def make_version(rng: random.Random, cancelled: bool = False) -> Version:
    dishes = rng.sample(DISHES, rng.randint(1, 4))
    items = [(name, rng.randint(1, 3), price) for name, price in dishes]
    return Version(items, rng.randint(50, 400), rng.choice([0, 0, 200, 300, 500]), cancelled)


def make_plans(args: argparse.Namespace, tenants: list[Tenant], rng: random.Random) -> list[Plan]:
    plans = []
    now = datetime.now(UTC)
    for n in range(args.orders):
        versions = [make_version(rng)]
        if rng.random() < args.update_rate:
            versions.append(make_version(rng))
        if rng.random() < args.cancel_rate:
            last = versions[-1]
            versions.append(Version(last.items, last.tax, last.tip, cancelled=True))
        source = "uber_eats" if rng.random() < args.uber_share else "pickup"
        plans.append(
            Plan(
                tenant=tenants[n % len(tenants)],
                source=source,
                external_id=f"lt-{args.run_id}-{n}",
                placed_at=now - timedelta(minutes=rng.randint(0, 600)),
                versions=versions,
                ooo=len(versions) > 1 and rng.random() < args.ooo_rate,
            )
        )
    return plans


def pickup_body(plan: Plan, n: int) -> bytes:
    v = plan.versions[n]
    return json.dumps(
        {
            "order_id": plan.external_id,
            "version": n + 1,
            "placed_at": plan.placed_at.isoformat(),
            "status": "cancelled" if v.cancelled else "completed",
            "tax_cents": v.tax,
            "tip_cents": v.tip,
            "items": [{"name": i, "quantity": q, "unit_price_cents": p} for i, q, p in v.items],
        }
    ).encode()


def uber_state(plan: Plan, n: int) -> str:
    v = plan.versions[n]
    return json.dumps(
        {
            "id": plan.external_id,
            "current_state": "CANCELED" if v.cancelled else "CREATED",
            "placed_at": plan.placed_at.isoformat(),
            "payment": {"charges": {"tax": {"amount": v.tax}, "tip": {"amount": v.tip}}},
            "cart": {
                "items": [
                    {
                        "title": i,
                        "quantity": q,
                        "price": {"unit_price": {"amount": p}, "total_price": {"amount": q * p}},
                    }
                    for i, q, p in v.items
                ]
            },
        }
    )


def uber_event_id(plan: Plan, n: int) -> str:
    return f"{plan.external_id}-v{n + 1}"


def uber_body(plan: Plan, n: int) -> bytes:
    kind = "orders.cancel" if plan.versions[n].cancelled else "orders.notification"
    meta = {"user_id": plan.tenant.store_id, "resource_id": plan.external_id}
    return json.dumps(
        {"event_id": uber_event_id(plan, n), "event_type": kind, "meta": meta}
    ).encode()


def sign(body: bytes, secret: str) -> str:
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


async def post(client: httpx.AsyncClient, stats: Stats, plan: Plan, body: bytes) -> None:
    if plan.source == "pickup":
        url = f"/v1/webhooks/pickup/{plan.tenant.id}"
        headers = {"X-DineOS-Signature": sign(body, plan.tenant.secret)}
    else:
        url, headers = "/v1/webhooks/uber-eats", {"X-Uber-Signature": sign(body, UBER_SECRET)}
    for attempt in range(1, 4):
        started = time.perf_counter()
        try:
            resp = await client.post(url, content=body, headers=headers)
        except httpx.TransportError as exc:
            # Like a real sender (Uber retries anything but a 200), retry when no answer came
            # back, e.g. a keep-alive connection the server closed at the same moment. The
            # retry is one more duplicate delivery, which the server must absorb.
            stats.retries[type(exc).__name__] += 1
            if attempt == 3:
                stats.statuses[type(exc).__name__] += 1
                return
            continue
        if resp.status_code < 500 or attempt == 3:
            break
        stats.retries[str(resp.status_code)] += 1  # a 5xx is retried too, after a pause
        await asyncio.sleep(1)
    stats.acks[plan.source].append(time.perf_counter() - started)
    stats.statuses[str(resp.status_code)] += 1
    stats.deliveries += 1
    if plan.source == "pickup" and resp.status_code == 200:
        result = resp.json()["result"]
        stats.pickup_results[result] += 1
        if result == "new":
            stats.pickup_new[plan.external_id] += 1


async def deliver(
    client: httpx.AsyncClient, stats: Stats, plan: Plan, body: bytes, rng: random.Random, dup: float
) -> None:
    """One delivery, or a duplicate pair (at the same moment, or one after the other)."""
    if rng.random() >= dup:
        await post(client, stats, plan, body)
    elif rng.random() < 0.5:
        await asyncio.gather(post(client, stats, plan, body), post(client, stats, plan, body))
    else:
        await post(client, stats, plan, body)
        await post(client, stats, plan, body)


async def run_order(
    client: httpx.AsyncClient,
    state: redis.Redis,
    stats: Stats,
    plan: Plan,
    rng: random.Random,
    dup: float,
) -> None:
    k = len(plan.versions)
    if plan.source == "pickup":
        order = list(range(k))
        if plan.ooo:
            order[-2], order[-1] = order[-1], order[-2]  # the older version arrives late: stale
        for n in order:
            await deliver(client, stats, plan, pickup_body(plan, n), rng, dup)
        return
    # Uber: the state moves forward in time; a late webhook only triggers another fetch.
    late = None
    for n in range(k):
        await state.set(f"fakeuber:{plan.external_id}", uber_state(plan, n))
        if plan.ooo and n == k - 2:
            late = n  # its webhook arrives after the next version's
            continue
        await deliver(client, stats, plan, uber_body(plan, n), rng, dup)
    if late is not None:
        await deliver(client, stats, plan, uber_body(plan, late), rng, dup)


async def setup_tenants(client: httpx.AsyncClient, args: argparse.Namespace) -> list[Tenant]:
    tenants = []
    for i in range(args.tenants):
        resp = await client.post(
            "/v1/auth/signup",
            json={
                "restaurant": f"Load test {args.run_id} #{i}",
                "timezone": "America/Toronto",
                "email": f"load-{args.run_id}-{i}@loadtest.invalid",
                "password": "loadtest-password-123",
            },
        )
        resp.raise_for_status()
        auth = {"Authorization": f"Bearer {resp.json()['access_token']}"}
        me = (await client.get("/v1/auth/me", headers=auth)).json()
        pickup = await client.post("/v1/integrations", json={"provider": "pickup"}, headers=auth)
        store_id = str(uuid.uuid4())
        pickup.raise_for_status()
        # An Uber store is proven through Uber's sign-in, which the fake can't play: insert
        # the verified claim directly, as the sign-in would (owner role, like the operator CLI).
        db = await asyncpg.connect(DB_URL)
        await db.execute(
            "INSERT INTO integrations (tenant_id, provider, external_store_id, auto_accept)"
            " VALUES ($1, 'uber_eats', $2, true)",
            uuid.UUID(me["tenant_id"]),
            store_id,
        )
        await db.close()
        tenants.append(Tenant(me["tenant_id"], pickup.json()["secret"], store_id))
    return tenants


async def pipeline_depth(db: asyncpg.Connection, broker: redis.Redis) -> dict[str, Any]:
    row = await db.fetchrow(
        "SELECT (SELECT count(*) FROM order_outbox) AS outbox,"
        " (SELECT count(*) FROM jobs WHERE status = 'queued' AND kind = 'sync_uber_eats_order')"
        "   AS sync_jobs,"
        " (SELECT count(*) FROM jobs WHERE status = 'queued' AND kind IN ('post_order',"
        "   'order_stock')) AS ledger_jobs"
    )
    waits = await db.fetch(
        "SELECT coalesce(wait_event_type || ':' || wait_event, 'CPU') AS w, count(*) AS n"
        " FROM pg_stat_activity WHERE state = 'active' AND pid <> pg_backend_pid()"
        " AND backend_type = 'client backend' GROUP BY 1"
    )
    return {
        **dict(row),
        "celery": await broker.llen("celery") + await broker.hlen("unacked"),
        "pg_active": {w["w"]: w["n"] for w in waits},
    }


async def sample(
    db: asyncpg.Connection,
    broker: redis.Redis,
    out: list[dict[str, Any]],
    t0: float,
    stop: asyncio.Event,
) -> None:
    while not stop.is_set():
        d = {"t": round(time.perf_counter() - t0, 1), **await pipeline_depth(db, broker)}
        out.append(d)
        if len(out) % 20 == 1:  # every 10 s: shows where the backlog is while it runs
            print(" ".join(f"{k}={v}" for k, v in d.items()), flush=True)
        await asyncio.sleep(0.5)


def pct(values: list[float], q: int) -> float:
    if len(values) < 2:
        return values[0] if values else float("nan")
    return statistics.quantiles(values, n=100, method="inclusive")[q - 1]


def ms(values: list[float]) -> str:
    return " ".join(f"p{q} {pct(values, q) * 1000:.1f}" for q in (50, 95, 99)) + " ms"


async def verify(
    db: asyncpg.Connection, plans: list[Plan], stats: Stats
) -> tuple[list[str], dict[str, Any]]:
    tenant_ids = list({uuid.UUID(p.tenant.id) for p in plans})
    bad: list[str] = []
    want = {(p.tenant.id, p.source, p.external_id): p for p in plans}
    rows = await db.fetch(
        "SELECT o.tenant_id::text AS tenant, o.source, o.external_id, o.status, o.total_cents,"
        " o.updated_at, e.received_at,"
        " (SELECT count(*) FROM order_items i WHERE i.order_id = o.id) AS items"
        " FROM orders o JOIN order_events e ON e.id = o.event_id WHERE o.tenant_id = ANY($1)",
        tenant_ids,
    )
    seen = Counter((r["tenant"], r["source"], r["external_id"]) for r in rows)
    doubled = sum(n - 1 for n in seen.values())
    missing = [k for k in want if k not in seen]
    extra = [k for k in seen if k not in want]
    if doubled:
        bad.append(f"{doubled} duplicate order rows")
    if missing:
        bad.append(f"{len(missing)} orders never projected (e.g. {missing[0][2]})")
    if extra:
        bad.append(f"{len(extra)} unexpected orders")
    stale = 0
    for r in rows:
        p = want.get((r["tenant"], r["source"], r["external_id"]))
        if p is None:
            continue
        last = p.versions[-1]
        status = "cancelled" if last.cancelled else "completed"
        if (r["status"], r["total_cents"], r["items"]) != (status, last.total(), len(last.items)):
            stale += 1
    if stale:
        bad.append(f"{stale} orders not at their latest version")

    # Webhook receipt of the final version -> order row updated with it, both on the DB clock.
    deliveries = {
        (str(d["tenant_id"]), d["event_id"]): d["received_at"]
        for d in await db.fetch(
            "SELECT tenant_id, event_id, received_at FROM webhook_deliveries"
            " WHERE tenant_id = ANY($1)",
            tenant_ids,
        )
    }
    e2e: dict[str, list[float]] = {"pickup": [], "uber_eats": []}
    for r in rows:
        p = want.get((r["tenant"], r["source"], r["external_id"]))
        if p is None:
            continue
        if p.source == "pickup":
            received = r["received_at"]
        else:
            received = deliveries.get((r["tenant"], uber_event_id(p, len(p.versions) - 1)))
        if received is not None:
            e2e[p.source].append((r["updated_at"] - received).total_seconds())
    uber_events = {
        uber_event_id(p, n)
        for p in plans
        if p.source == "uber_eats"
        for n in range(len(p.versions))
    }
    if len(deliveries) != len(uber_events):
        bad.append(f"{len(deliveries)} Uber deliveries stored, {len(uber_events)} sent")

    unbalanced = await db.fetchval(
        "SELECT count(*) FROM (SELECT transaction_id FROM ledger_entries WHERE tenant_id = ANY($1)"
        " GROUP BY 1 HAVING sum(amount_cents) <> 0) t",
        tenant_ids,
    )
    if unbalanced:
        bad.append(f"{unbalanced} unbalanced ledger transactions")
    books = await db.fetch(
        "SELECT o.status, 'sale:' || o.event_id AS want, ARRAY(SELECT s.idempotency_key"
        "  FROM ledger_transactions s WHERE s.order_id = o.id AND s.kind = 'sale'"
        "  AND NOT EXISTS (SELECT 1 FROM ledger_transactions r WHERE r.reverses_id = s.id))"
        "  AS live FROM orders o WHERE o.tenant_id = ANY($1)",
        tenant_ids,
    )
    wrong_books = sum(
        1 for b in books if b["live"] != ([] if b["status"] == "cancelled" else [b["want"]])
    )
    if wrong_books:
        bad.append(f"{wrong_books} orders whose books don't net to their latest version")
    failed = await db.fetchval(
        "SELECT count(*) FROM jobs WHERE tenant_id = ANY($1) AND status = 'failed'", tenant_ids
    )
    if failed:
        bad.append(f"{failed} failed jobs")
    errors = {s: n for s, n in stats.statuses.items() if s != "200"}
    if errors:
        bad.append(f"non-200 webhook answers: {errors}")
    twice = sum(1 for n in stats.pickup_new.values() if n > 1)
    if twice:
        bad.append(f"{twice} pickup orders answered 'new' more than once")
    first = min(r["received_at"] for r in rows) if rows else None
    last_projected = max(r["updated_at"] for r in rows) if rows else None
    span = (last_projected - first).total_seconds() if first and last_projected else float("nan")
    return bad, {"e2e": e2e, "orders": len(rows), "db_span_s": span, "ledger_txns": len(books)}


async def wait_drained(db: asyncpg.Connection, broker: redis.Redis, limit_s: float) -> float | None:
    """Seconds until nothing is left anywhere in the pipeline (twice in a row), or None."""
    started, calm = time.perf_counter(), 0
    while time.perf_counter() - started < limit_s:
        d = await pipeline_depth(db, broker)
        calm = calm + 1 if d["outbox"] + d["sync_jobs"] + d["ledger_jobs"] + d["celery"] == 0 else 0
        if calm == 2:
            return time.perf_counter() - started
        await asyncio.sleep(0.25)
    return None


def send_share(args: argparse.Namespace, plans: list[Plan], proc: int) -> Stats:
    """One sender process: its share of the orders over its share of the clients. Several
    processes, because one Python process tops out at one core before the API does."""
    return asyncio.run(_send_share(args, plans, proc))


async def _send_share(args: argparse.Namespace, plans: list[Plan], proc: int) -> Stats:
    clients = max(1, args.clients // args.procs)
    limits = httpx.Limits(max_connections=clients * 2, max_keepalive_connections=clients * 2)
    stats, todo = Stats(), deque(plans)
    state = redis.Redis.from_url(f"{REDIS_URL}/2")
    async with httpx.AsyncClient(base_url=args.api, limits=limits, timeout=60) as client:

        async def client_loop(seed: int) -> None:
            crng = random.Random(seed)
            while todo:
                await run_order(client, state, stats, todo.popleft(), crng, args.dup_rate)

        seeds = (args.seed * 100_000 + proc * 1000 + i for i in range(clients))
        await asyncio.gather(*(client_loop(seed) for seed in seeds))
    return stats


def merge(parts: list[Stats]) -> Stats:
    total = Stats()
    for part in parts:
        for source, values in part.acks.items():
            total.acks[source] += values
        total.statuses += part.statuses
        total.pickup_results += part.pickup_results
        total.pickup_new += part.pickup_new
        total.retries += part.retries
        total.deliveries += part.deliveries
    return total


async def main(args: argparse.Namespace) -> int:
    rng = random.Random(args.seed)
    async with httpx.AsyncClient(base_url=args.api, timeout=60) as client:
        tenants = await setup_tenants(client, args)
    plans = make_plans(args, tenants, rng)
    broker = redis.Redis.from_url(f"{REDIS_URL}/1")
    db = await asyncpg.connect(DB_URL)
    sampler_db = await asyncpg.connect(DB_URL)
    samples: list[dict[str, Any]] = []
    stop = asyncio.Event()

    t0 = time.perf_counter()
    sampler = asyncio.create_task(sample(sampler_db, broker, samples, t0, stop))
    loop = asyncio.get_running_loop()
    with ProcessPoolExecutor(args.procs) as pool:
        shares = [
            loop.run_in_executor(pool, send_share, args, plans[i :: args.procs], i)
            for i in range(args.procs)
        ]
        stats = merge(await asyncio.gather(*shares))
    sent_s = time.perf_counter() - t0
    drained_s = await wait_drained(db, broker, args.drain_timeout)
    stop.set()
    await sampler
    bad, found = await verify(db, plans, stats)
    if drained_s is None:
        bad.append(f"pipeline not drained after {args.drain_timeout} s")

    acks = stats.acks["pickup"] + stats.acks["uber_eats"]
    peaks = {
        k: max((s[k] for s in samples), default=0)
        for k in ("outbox", "sync_jobs", "ledger_jobs", "celery")
    }
    waits: Counter[str] = Counter()
    for s in samples:
        waits.update(s["pg_active"])
    versions = sum(len(p.versions) for p in plans)
    total_s = sent_s + (drained_s or 0)
    print(
        f"run {args.run_id}: {args.orders} orders ({versions} versions) over {args.tenants}"
        f" tenants, {args.clients} clients, seed {args.seed}, {os.cpu_count()} CPUs"
    )
    print(
        f"deliveries {stats.deliveries} in {sent_s:.1f} s = {stats.deliveries / sent_s:.0f}/s;"
        f" statuses {dict(stats.statuses)}; pickup results {dict(stats.pickup_results)};"
        f" transport retries {dict(stats.retries)}"
    )
    print(
        f"webhook ack  all {ms(acks)} | pickup {ms(stats.acks['pickup'])}"
        f" | uber {ms(stats.acks['uber_eats'])}"
    )
    for source, values in found["e2e"].items():
        if values:
            print(f"e2e {source:9} webhook -> projected {ms(values)} (max {max(values):.1f} s)")
    print(
        f"drained {drained_s if drained_s is None else round(drained_s, 1)} s after the last"
        f" send; {found['orders']} orders in {total_s:.1f} s = {found['orders'] / total_s:.0f}"
        f" orders/s end to end (DB first receipt -> last projection {found['db_span_s']:.1f} s)"
    )
    print(f"peak backlog {peaks}; postgres active-backend samples {dict(waits.most_common(6))}")
    for line in bad:
        print(f"VIOLATION: {line}")
    print("OK: no violations" if not bad else f"FAILED: {len(bad)} violations")
    return 1 if bad else 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--api", default=os.environ.get("LOADTEST_API_URL", "http://api:8000"))
    ap.add_argument("--orders", type=int, default=10_000)
    ap.add_argument("--tenants", type=int, default=4)
    ap.add_argument("--clients", type=int, default=64, help="concurrent senders, in total")
    ap.add_argument("--procs", type=int, default=4, help="sender processes")
    ap.add_argument("--uber-share", type=float, default=0.5)
    ap.add_argument("--update-rate", type=float, default=0.3, help="orders with an edit")
    ap.add_argument("--cancel-rate", type=float, default=0.03)
    ap.add_argument("--dup-rate", type=float, default=0.25, help="deliveries sent twice")
    ap.add_argument("--ooo-rate", type=float, default=0.5, help="multi-version orders reordered")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--drain-timeout", type=float, default=1800)
    ap.add_argument("--run-id", default=datetime.now(UTC).strftime("%m%d%H%M%S"))
    return ap.parse_args(argv)


if __name__ == "__main__":
    sys.exit(asyncio.run(main(parse_args())))
