"""Job queue: outbox semantics, tenant scoping, retries, and SKIP LOCKED between workers."""

import asyncio
import uuid
from typing import Any
from uuid import UUID

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app import jobs, worker
from app.config import MigrationSettings, settings
from app.db import SessionLocal, set_tenant
from tests.conftest import MakeTenant

pytestmark = pytest.mark.anyio


def kind() -> str:
    """Unique per test, so run_once never claims another test's leftover jobs."""
    return f"test_{uuid.uuid4().hex[:8]}"


async def in_tenant(tenant_id: UUID, sql: str, **params: Any) -> Any:
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant_id)
        return (await session.execute(text(sql), params)).one_or_none()


async def enqueue(tenant_id: UUID, k: str, payload: dict[str, Any]) -> UUID:
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant_id)
        job_id = await jobs.enqueue(session, k, payload)
        assert job_id is not None
        return job_id


async def test_rolled_back_transaction_enqueues_nothing(make_tenant: MakeTenant) -> None:
    tenant, k = await make_tenant(), kind()
    with pytest.raises(RuntimeError):
        async with SessionLocal() as session, session.begin():
            await set_tenant(session, tenant)
            await jobs.enqueue(session, k, {})
            raise RuntimeError("state change failed")
    assert await jobs.run_once([k]) is None


async def test_handler_runs_in_jobs_tenant(make_tenant: MakeTenant) -> None:
    tenant, k = await make_tenant(), kind()
    seen: list[tuple[dict[str, Any], str]] = []

    @jobs.job(k)
    async def handler(session: AsyncSession, payload: dict[str, Any]) -> None:
        tid = await session.scalar(text("SELECT current_setting('app.tenant_id')"))
        seen.append((payload, tid))

    job_id = await enqueue(tenant, k, {"receipt_id": "r1"})
    assert await jobs.run_once([k]) == job_id
    assert seen == [({"receipt_id": "r1"}, str(tenant))]
    row = await in_tenant(tenant, "SELECT status, attempts FROM jobs WHERE id = :id", id=job_id)
    assert tuple(row) == ("done", 1)
    assert await jobs.run_once([k]) is None  # done jobs are never claimed again


async def test_failure_rolls_back_handler_and_retries(make_tenant: MakeTenant) -> None:
    tenant, k = await make_tenant(), kind()

    @jobs.job(k)
    async def flaky(session: AsyncSession, payload: dict[str, Any]) -> None:
        await session.execute(text("INSERT INTO suppliers (name) VALUES ('half-done work')"))
        raise ValueError("Claude timed out")

    job_id = await enqueue(tenant, k, {})
    await in_tenant(
        tenant, "UPDATE jobs SET max_attempts = 2 WHERE id = :id RETURNING id", id=job_id
    )

    await jobs.run_once([k])
    row = await in_tenant(
        tenant,
        "SELECT status, attempts, last_error, run_after > now() FROM jobs WHERE id = :id",
        id=job_id,
    )
    assert tuple(row) == ("queued", 1, "ValueError: Claude timed out", True)
    assert await jobs.run_once([k]) is None  # backing off: not ready yet
    assert (await in_tenant(tenant, "SELECT count(*) FROM suppliers"))[0] == 0  # savepoint undo

    await in_tenant(
        tenant, "UPDATE jobs SET run_after = now() WHERE id = :id RETURNING id", id=job_id
    )
    await jobs.run_once([k])
    row = await in_tenant(tenant, "SELECT status, attempts FROM jobs WHERE id = :id", id=job_id)
    assert tuple(row) == ("failed", 2)  # dead-lettered, kept for inspection


async def test_give_up_hook_runs_once_after_the_last_attempt(make_tenant: MakeTenant) -> None:
    """The hook's writes commit with the failed job; a hook that itself fails still leaves the
    job failed (not re-claimed in a hot loop)."""
    tenant, k, k_bad = await make_tenant(), kind(), kind()
    seen: list[str] = []

    async def note(session: AsyncSession, payload: dict[str, Any], error: str) -> None:
        seen.append(error)
        await session.execute(text("INSERT INTO suppliers (name) VALUES ('gave up')"))

    async def broken(session: AsyncSession, payload: dict[str, Any], error: str) -> None:
        await session.execute(text("INSERT INTO no_such_table VALUES (1)"))

    async def fail(session: AsyncSession, payload: dict[str, Any]) -> None:
        raise ValueError("down")

    jobs.job(k, on_give_up=note)(fail)
    jobs.job(k_bad, on_give_up=broken)(fail)
    for kd in (k, k_bad):
        job_id = await enqueue(tenant, kd, {})
        await in_tenant(
            tenant, "UPDATE jobs SET max_attempts = 1 WHERE id = :id RETURNING id", id=job_id
        )
        await jobs.run_once([kd])
        row = await in_tenant(tenant, "SELECT status, attempts FROM jobs WHERE id = :id", id=job_id)
        assert tuple(row) == ("failed", 1)
    assert seen == ["ValueError: down"]
    assert (await in_tenant(tenant, "SELECT count(*) FROM suppliers"))[0] == 1


async def test_concurrent_workers_claim_different_jobs(make_tenant: MakeTenant) -> None:
    """Both handlers block until released. If claiming didn't SKIP LOCKED rows, the second
    worker would wait on the first job's lock and never start: the test would time out."""
    tenant, k = await make_tenant(), kind()
    started: list[str] = []
    release, both_started = asyncio.Event(), asyncio.Event()

    @jobs.job(k)
    async def slow(session: AsyncSession, payload: dict[str, Any]) -> None:
        started.append(payload["n"])
        if len(started) == 2:
            both_started.set()
        await release.wait()

    await enqueue(tenant, k, {"n": "first"})
    await enqueue(tenant, k, {"n": "second"})
    workers = [asyncio.create_task(jobs.run_once([k])) for _ in range(2)]
    try:
        async with asyncio.timeout(15):
            await both_started.wait()
    finally:
        release.set()  # on failure too: otherwise the held row lock blocks fixture cleanup
    assert sorted(started) == ["first", "second"]
    assert len(set(await asyncio.gather(*workers))) == 2


def test_backoff_doubles_and_caps() -> None:
    assert [jobs.backoff_seconds(n) for n in (1, 2, 3)] == [2, 4, 8]
    assert jobs.backoff_seconds(30) == 600


async def test_urgent_kind_runs_before_older_jobs(make_tenant: MakeTenant) -> None:
    tenant, slow, urgent = await make_tenant(), kind(), kind()
    ran: list[str] = []

    @jobs.job(slow)
    async def slow_handler(session: AsyncSession, payload: dict[str, Any]) -> None:
        ran.append(slow)

    @jobs.job(urgent)
    async def urgent_handler(session: AsyncSession, payload: dict[str, Any]) -> None:
        ran.append(urgent)

    await enqueue(tenant, slow, {})
    await enqueue(tenant, urgent, {})  # queued later, still runs first
    assert await jobs.run_next([urgent], [slow, urgent]) is not None
    assert await jobs.run_next([urgent], [slow, urgent]) is not None
    assert ran == [urgent, slow]


async def test_enqueue_wakes_listeners_and_old_done_jobs_are_pruned(
    make_tenant: MakeTenant,
) -> None:
    """The worker LISTENs instead of only polling: a committed enqueue notifies at once.
    prune_jobs drops done jobs past the window and keeps recent and failed ones."""
    tenant, k = await make_tenant(), kind()
    dsn = make_url(settings.database_url).set(drivername="postgresql")
    listener = await asyncpg.connect(dsn.render_as_string(hide_password=False))
    woke = asyncio.Event()
    await listener.add_listener(worker.WAKE_CHANNEL, lambda *_: woke.set())
    try:
        ids = [await enqueue(tenant, k, {}) for _ in range(3)]
        await asyncio.wait_for(woke.wait(), 2)
    finally:
        await listener.close()

    owner = create_async_engine(MigrationSettings().migration_database_url)
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "UPDATE jobs SET status = s, updated_at = now() - interval '8 days'"
                " FROM (VALUES (CAST(:a AS uuid), 'done'), (CAST(:b AS uuid), 'failed')) v(id, s)"
                " WHERE jobs.id = v.id"
            ),
            {"a": ids[0], "b": ids[1]},
        )
        await conn.execute(text("UPDATE jobs SET status = 'done' WHERE id = :c"), {"c": ids[2]})
    await owner.dispose()
    await worker.prune()
    left = await in_tenant(
        tenant, "SELECT array_agg(id ORDER BY id) FROM jobs WHERE id = ANY(:ids)", ids=ids
    )
    assert left[0] == sorted(ids[1:])  # old failed and recent done stay
