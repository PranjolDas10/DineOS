"""Closing checklists: daily runs, offline-safe check-offs, overdue alerts, the daily job chain."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import jwt
import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.auth.tokens import issue_access
from app.checklists import service
from app.config import MigrationSettings
from app.db import SessionLocal, set_tenant
from tests.conftest import MakeTenant, add_user, auth_headers

pytestmark = pytest.mark.anyio
TUESDAY = "2026-10-20"
CLOSE = {
    "name": "Close",
    "days_of_week": [0, 1, 2, 3, 4, 5, 6],
    "due_minutes": 23 * 60 + 30,  # 23:30 local
    "items": [
        {"label": "Fryer off"},
        {"label": "Walk-in at 38F or below"},
        {"label": "Cash counted"},
    ],
}


@pytest.fixture
async def tenant(make_tenant: MakeTenant) -> tuple[UUID, dict[str, str]]:
    tenant_id = await make_tenant()
    owner = create_async_engine(MigrationSettings().migration_database_url)
    async with owner.begin() as conn:
        await conn.execute(
            text("UPDATE tenants SET timezone = 'America/New_York' WHERE id = :t"), {"t": tenant_id}
        )
    await owner.dispose()
    return tenant_id, auth_headers(tenant_id)


@asynccontextmanager
async def as_tenant(tenant_id: UUID) -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session, session.begin():
        await set_tenant(session, tenant_id)
        yield session


async def today(client: AsyncClient, h: dict[str, str], day: str = TUESDAY) -> Any:
    """The day's job (what runs at local midnight), then the read."""
    tid = UUID(jwt.decode(h["Authorization"][7:], options={"verify_signature": False})["tid"])
    async with as_tenant(tid) as session:
        await service.checklist_day(session, {"date": day})
    resp = await client.get("/v1/checklists/today", params={"day": day}, headers=h)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def history_on(client: AsyncClient, h: dict[str, str], day: str) -> list[Any]:
    runs = (await client.get("/v1/checklists/runs", headers=h)).json()["items"]
    return [r for r in runs if r["business_date"] == day]


async def make_template(client: AsyncClient, h: dict[str, str], **overrides: Any) -> Any:
    resp = await client.post("/v1/checklists/templates", json={**CLOSE, **overrides}, headers=h)
    assert resp.status_code == 201, resp.text
    return resp.json()


def op(item_id: str, at: str, checked: bool = True) -> dict[str, Any]:
    return {"id": str(uuid.uuid4()), "item_id": item_id, "checked": checked, "checked_at": at}


async def test_runs_are_created_once_with_an_overdue_job(
    client: AsyncClient, tenant: tuple[UUID, dict[str, str]]
) -> None:
    tenant_id, h = tenant
    await make_template(client, h)
    first, again = await today(client, h), await today(client, h)
    [run] = first["runs"]
    assert again["runs"][0]["id"] == run["id"]  # idempotent: one run per template per day
    assert (run["done"], run["total"]) == (0, 3)
    # 23:30 New York (EDT, UTC-4) on Oct 20 = 03:30 UTC on Oct 21.
    assert run["due_at"].startswith("2026-10-21T03:30")

    async with as_tenant(tenant_id) as session:
        overdue = await session.scalar(
            text("SELECT run_after FROM jobs WHERE dedupe_key = :k"),
            {"k": f"checklist_overdue:{run['id']}"},
        )
        chain = await session.scalar(text("SELECT count(*) FROM jobs WHERE kind = 'checklist_day'"))
    assert overdue == datetime(2026, 10, 21, 3, 30, tzinfo=UTC)
    # Real today + tomorrow (template created), Oct 21 (Oct 20's job ran twice: one next day).
    assert chain == 3


async def test_reading_today_writes_nothing(
    client: AsyncClient, tenant: tuple[UUID, dict[str, str]]
) -> None:
    """Phones and open web tabs poll /today; a read must not create runs or queue jobs."""
    tenant_id, h = tenant
    await make_template(client, h)

    async def counts() -> tuple[int, int]:
        async with as_tenant(tenant_id) as session:
            runs = await session.scalar(text("SELECT count(*) FROM checklist_runs"))
            queued = await session.scalar(text("SELECT count(*) FROM jobs"))
        return int(runs or 0), int(queued or 0)

    before = await counts()
    for day in (None, "2026-10-19"):
        resp = await client.get(
            "/v1/checklists/today", params={"day": day} if day else {}, headers=h
        )
        assert resp.status_code == 200
    assert await counts() == before
    assert before[0] == 1  # creating the template made today's run at once


async def test_templates_only_run_on_their_weekdays(
    client: AsyncClient, tenant: tuple[UUID, dict[str, str]]
) -> None:
    _, h = tenant
    await make_template(client, h, days_of_week=[0])  # Mondays only
    assert (await today(client, h, TUESDAY))["runs"] == []
    assert len((await today(client, h, "2026-10-19"))["runs"]) == 1


async def test_checks_are_idempotent_and_order_independent(
    client: AsyncClient, tenant: tuple[UUID, dict[str, str]]
) -> None:
    _, h = tenant
    await make_template(client, h)
    [run] = (await today(client, h))["runs"]
    fryer, walk_in, cash = (i["id"] for i in run["items"])
    url = f"/v1/checklists/runs/{run['id']}/checks"
    batch = {"checks": [op(i, "2026-10-21T03:00Z") for i in (fryer, walk_in, cash)]}

    done = (await client.post(url, json=batch, headers=h)).json()
    replay = (await client.post(url, json=batch, headers=h)).json()  # sync retried
    assert done["done"] == replay["done"] == 3
    assert done["completed_at"] is not None

    # An older uncheck that only now arrives from an offline phone doesn't undo the newer check.
    late = {"checks": [op(fryer, "2026-10-21T02:00Z", checked=False)]}
    assert (await client.post(url, json=late, headers=h)).json()["done"] == 3
    # A newer uncheck does, and the run is no longer complete.
    newer = (
        await client.post(
            url, json={"checks": [op(fryer, "2026-10-21T03:10Z", checked=False)]}, headers=h
        )
    ).json()
    assert (newer["done"], newer["completed_at"]) == (2, None)

    stranger = {"checks": [op(str(uuid.uuid4()), "2026-10-21T03:00Z")]}
    assert (await client.post(url, json=stranger, headers=h)).status_code == 422


async def test_completion_time_is_when_the_phone_finished_not_when_it_synced(
    client: AsyncClient, tenant: tuple[UUID, dict[str, str]]
) -> None:
    """A phone that finished offline before the due time and syncs after it must not be Late."""
    _, h = tenant
    await make_template(client, h)
    [run] = (await today(client, h))["runs"]
    fryer, walk_in, cash = (i["id"] for i in run["items"])
    url = f"/v1/checklists/runs/{run['id']}/checks"
    # Due 03:30Z; finished at 03:10Z on the device, synced now (long after).
    first = {"checks": [op(fryer, "2026-10-21T03:05Z"), op(walk_in, "2026-10-21T03:10Z")]}
    assert (await client.post(url, json=first, headers=h)).json()["completed_at"] is None
    last = {"checks": [op(cash, "2026-10-21T03:08Z")]}
    done = (await client.post(url, json=last, headers=h)).json()
    assert datetime.fromisoformat(done["completed_at"]) == datetime(2026, 10, 21, 3, 10, tzinfo=UTC)
    assert datetime.fromisoformat(done["completed_at"]) < datetime.fromisoformat(run["due_at"])

    # An older event arriving later changes nothing; a newer recheck moves it.
    older = {"checks": [op(fryer, "2026-10-21T03:00Z", checked=False)]}
    assert (await client.post(url, json=older, headers=h)).json()["completed_at"] == done[
        "completed_at"
    ]
    redo = {"checks": [op(cash, "2026-10-21T03:20Z", checked=False), op(cash, "2026-10-21T03:25Z")]}
    again = (await client.post(url, json=redo, headers=h)).json()
    assert datetime.fromisoformat(again["completed_at"]) == datetime(
        2026, 10, 21, 3, 25, tzinfo=UTC
    )


async def test_overdue_alert_fires_once_and_not_for_finished_runs(
    client: AsyncClient, tenant: tuple[UUID, dict[str, str]]
) -> None:
    tenant_id, h = tenant
    await make_template(client, h)
    [run] = (await today(client, h))["runs"]
    url = f"/v1/checklists/runs/{run['id']}/checks"
    await client.post(
        url, json={"checks": [op(run["items"][0]["id"], "2026-10-21T03:00Z")]}, headers=h
    )

    for _ in range(2):  # the job ran twice (at-least-once delivery): still one alert
        async with as_tenant(tenant_id) as session:
            await service.checklist_overdue(session, {"run_id": run["id"]})
    alerts = (await client.get("/v1/alerts", headers=h)).json()["items"]
    assert [(a["title"], a["body"]) for a in alerts] == [
        ("Close not finished", "1 of 3 items done; it was due at 23:30.")
    ]

    # Monday's run gets finished in time: its overdue job finds nothing to say.
    [monday] = (await today(client, h, "2026-10-19"))["runs"]
    checks = [op(i["id"], "2026-10-20T03:00Z") for i in monday["items"]]
    await client.post(
        f"/v1/checklists/runs/{monday['id']}/checks", json={"checks": checks}, headers=h
    )
    async with as_tenant(tenant_id) as session:
        await service.checklist_overdue(session, {"run_id": monday["id"]})
    assert len((await client.get("/v1/alerts", headers=h)).json()["items"]) == 1


async def test_daily_job_creates_runs_and_schedules_next_day_once(
    client: AsyncClient, tenant: tuple[UUID, dict[str, str]]
) -> None:
    tenant_id, h = tenant
    await make_template(client, h)
    for _ in range(2):  # retried job: no duplicate runs, no forked chain
        async with as_tenant(tenant_id) as session:
            await service.checklist_day(session, {"date": "2026-11-05"})
    async with as_tenant(tenant_id) as session:
        runs = await session.scalar(
            text("SELECT count(*) FROM checklist_runs WHERE business_date = '2026-11-05'")
        )
        next_day = (
            await session.execute(
                text("SELECT run_after FROM jobs WHERE dedupe_key = 'checklist_day:2026-11-06'")
            )
        ).all()
    assert runs == 1
    # Nov 6 00:00 New York is EST (UTC-5) after the Nov 1 DST change: 05:00 UTC.
    assert next_day == [(datetime(2026, 11, 6, 5, 0, tzinfo=UTC),)]


async def test_editing_a_template_leaves_todays_run_alone(
    client: AsyncClient, tenant: tuple[UUID, dict[str, str]]
) -> None:
    _, h = tenant
    template = await make_template(client, h)
    [run] = (await today(client, h))["runs"]
    resp = await client.patch(
        f"/v1/checklists/templates/{template['id']}",
        json={"items": [{"label": "Only this now"}]},
        headers={**h, "If-Match": '"1"'},
    )
    assert resp.status_code == 200
    [same] = (await today(client, h))["runs"]
    assert [i["label"] for i in same["items"]] == [i["label"] for i in run["items"]]


async def test_photo_proof_attaches_after_the_check_syncs(
    client: AsyncClient, tenant: tuple[UUID, dict[str, str]], make_tenant: MakeTenant
) -> None:
    tenant_id, h = tenant
    await make_template(client, h)
    [run] = (await today(client, h))["runs"]
    fryer = run["items"][0]["id"]
    check = op(fryer, "2026-10-21T03:00Z")
    upload = await client.post(
        "/v1/checklists/upload-url", json={"content_type": "image/jpeg"}, headers=h
    )
    key = upload.json()["object_key"]
    assert key.startswith(f"{tenant_id}/")
    photo_url = f"/v1/checklists/checks/{check['id']}/photo"

    # The photo's upload finished before the check synced: not found yet, the phone retries.
    assert (await client.put(photo_url, json={"object_key": key}, headers=h)).status_code == 404
    url = f"/v1/checklists/runs/{run['id']}/checks"
    await client.post(url, json={"checks": [check]}, headers=h)
    first = await client.put(photo_url, json={"object_key": key}, headers=h)
    again = await client.put(photo_url, json={"object_key": key}, headers=h)  # retried
    assert first.status_code == again.status_code == 200, first.text
    assert key in first.json()["items"][0]["photo_url"]
    assert first.json()["items"][1]["photo_url"] is None

    other = await make_tenant()
    theirs = (
        await client.post(
            "/v1/checklists/upload-url",
            json={"content_type": "image/jpeg"},
            headers=auth_headers(other),
        )
    ).json()["object_key"]
    resp = await client.put(photo_url, json={"object_key": theirs}, headers=h)
    assert resp.status_code == 422  # can't point at another restaurant's file

    # History shows the proof. Unchecking hides it, and a later re-check needs its own photo:
    # an older check's photo is never shown as proof for a newer one.
    [past] = await history_on(client, h, TUESDAY)
    assert key in past["items"][0]["photo_url"]
    await client.post(url, json={"checks": [op(fryer, "2026-10-21T03:05Z", False)]}, headers=h)
    [past] = await history_on(client, h, TUESDAY)
    assert past["items"][0]["photo_url"] is None
    recheck = op(fryer, "2026-10-21T03:10Z")
    resp = await client.post(url, json={"checks": [recheck]}, headers=h)
    assert resp.json()["items"][0]["photo_url"] is None
    resp = await client.put(
        f"/v1/checklists/checks/{recheck['id']}/photo", json={"object_key": key}, headers=h
    )
    assert key in resp.json()["items"][0]["photo_url"]


async def test_history_pages_most_recent_day_first(
    client: AsyncClient, tenant: tuple[UUID, dict[str, str]]
) -> None:
    _, h = tenant
    await make_template(client, h)
    for day in ("2026-10-19", "2026-10-21", "2026-10-20"):
        await today(client, h, day)
    # Creating the template also made the real today's run, the most recent of all.
    real_today = str(datetime.now(ZoneInfo("America/New_York")).date())
    page = (await client.get("/v1/checklists/runs", params={"limit": 2}, headers=h)).json()
    assert [r["business_date"] for r in page["items"]] == [real_today, "2026-10-21"]
    rest = (
        await client.get(
            "/v1/checklists/runs", params={"limit": 2, "cursor": page["next_cursor"]}, headers=h
        )
    ).json()
    assert [r["business_date"] for r in rest["items"]] == ["2026-10-20", "2026-10-19"]
    assert rest["next_cursor"] is None


async def test_items_show_who_ticked_them_and_when(
    client: AsyncClient, tenant: tuple[UUID, dict[str, str]]
) -> None:
    tenant_id, h = tenant
    user_id = await add_user(tenant_id, f"priya.{uuid.uuid4().hex[:6]}@example.com", role="staff")
    staff = {"Authorization": f"Bearer {issue_access(user_id, tenant_id, 'staff')}"}

    await make_template(client, h)
    [run] = (await today(client, h))["runs"]
    fryer, walk_in = run["items"][0]["id"], run["items"][1]["id"]
    url = f"/v1/checklists/runs/{run['id']}/checks"
    resp = await client.post(url, json={"checks": [op(fryer, "2026-10-21T03:00Z")]}, headers=staff)
    items = resp.json()["items"]
    assert items[0]["checked_by"].startswith("priya.")
    assert items[0]["checked_at"].startswith("2026-10-21T03:00")
    # Someone who has since left the restaurant shows as unknown, not an error.
    await client.post(url, json={"checks": [op(walk_in, "2026-10-21T03:01Z")]}, headers=staff)
    assert (await client.delete(f"/v1/auth/members/{user_id}", headers=h)).status_code == 204
    [seen] = (await today(client, h))["runs"]
    assert [i["checked_by"] is None for i in seen["items"]] == [True, True, True]
    assert seen["items"][1]["checked_at"] is not None  # checked, by nobody we can name
    assert seen["items"][2]["checked_at"] is None  # not checked: no stale who or when
    # Unchecking clears them.
    await client.post(url, json={"checks": [op(fryer, "2026-10-21T03:05Z", False)]}, headers=h)
    [seen] = (await today(client, h))["runs"]
    assert seen["items"][0]["checked_by"] is None and seen["items"][0]["checked_at"] is None


async def test_staff_see_checklists_but_only_managers_edit_templates(
    client: AsyncClient, tenant: tuple[UUID, dict[str, str]]
) -> None:
    tenant_id, h = tenant
    staff = auth_headers(tenant_id, "staff")
    template = await make_template(client, h)
    assert (await client.get("/v1/checklists/today", headers=staff)).status_code == 200
    assert (await client.get("/v1/checklists/runs", headers=staff)).status_code == 200
    assert (await client.get("/v1/checklists/templates", headers=staff)).status_code == 200
    made = await client.post("/v1/checklists/templates", json=CLOSE, headers=staff)
    assert made.status_code == 403
    edit = await client.patch(
        f"/v1/checklists/templates/{template['id']}",
        json={"active": False},
        headers={**staff, "If-Match": '"1"'},
    )
    assert edit.status_code == 403


async def test_a_phone_clock_ahead_cannot_complete_a_run_in_the_future(
    client: AsyncClient, tenant: tuple[UUID, dict[str, str]]
) -> None:
    _, h = tenant
    await make_template(client, h)
    [run] = (await today(client, h))["runs"]
    url = f"/v1/checklists/runs/{run['id']}/checks"
    ahead = {"checks": [op(i["id"], "2099-01-01T00:00Z") for i in run["items"]]}
    done = (await client.post(url, json=ahead, headers=h)).json()
    assert datetime.fromisoformat(done["completed_at"]) <= datetime.now(UTC)
