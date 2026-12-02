"""Closing checklists: recurring templates become one run per business day, staff tick items
off (online or offline), and an alert fires if a run isn't finished by its due time.

Scheduling uses the job queue only:
- checklist_day(D) creates D's runs, then enqueues checklist_day(D+1) for local midnight.
  dedupe_key "checklist_day:<date>" makes each day's job at-most-once, so the chain can't fork;
  If a day's job fails for good, its give-up hook still schedules the next day, and every
  template write re-seeds the chain (ensure_schedule). GET /today only reads.
- Creating a run enqueues checklist_overdue(run) for the run's due time.
"""

import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import any_, select, text, tuple_
from sqlalchemy.dialects.postgresql import distinct_on, insert
from sqlalchemy.ext.asyncio import AsyncSession

from app import crud, jobs, storage
from app.alerts import service as alerts
from app.api import Problem
from app.checklists.models import Check, Run, Template


async def tenant_tz(session: AsyncSession) -> ZoneInfo:
    return ZoneInfo(await session.scalar(text("SELECT timezone FROM tenants")))  # RLS: own row


def local_midnight(day: date, tz: ZoneInfo) -> datetime:
    return datetime.combine(day, time(0), tz)


async def local_today(session: AsyncSession, tz: ZoneInfo | None = None) -> date:
    return datetime.now(tz or await tenant_tz(session)).date()


async def materialize(session: AsyncSession, day: date, tz: ZoneInfo | None = None) -> None:
    """Create the day's runs from active templates. Idempotent (one run per template per day)."""
    tz = tz or await tenant_tz(session)
    templates = await session.scalars(
        select(Template).where(Template.active, any_(Template.days_of_week) == day.weekday())
    )
    for t in templates:
        # Wall-clock arithmetic on an aware datetime: "due 23:30" stays 23:30 across DST.
        due_at = local_midnight(day, tz) + timedelta(minutes=t.due_minutes)
        run_id = await session.scalar(
            insert(Run)
            .values(template_id=t.id, name=t.name, business_date=day, due_at=due_at, items=t.items)
            .on_conflict_do_nothing(index_elements=["template_id", "business_date"])
            .returning(Run.id)
        )
        if run_id is not None:
            await jobs.enqueue(
                session,
                "checklist_overdue",
                {"run_id": str(run_id)},
                run_after=due_at,
                dedupe_key=f"checklist_overdue:{run_id}",
            )


async def _schedule_day(session: AsyncSession, day: date, run_after: datetime | None) -> None:
    key = f"checklist_day:{day}"  # at most one job per day: the chain can't fork
    queued = await jobs.enqueue(
        session, "checklist_day", {"date": day.isoformat()}, run_after=run_after, dedupe_key=key
    )
    if queued is None and run_after is not None:  # already waiting: re-time it (new timezone)
        await session.execute(
            text("UPDATE jobs SET run_after = :r WHERE dedupe_key = :k AND status = 'queued'"),
            {"r": run_after, "k": key},
        )


async def ensure_schedule(session: AsyncSession, today: date, tz: ZoneInfo | None = None) -> None:
    """Seed (or re-seed) the daily chain: today's job now, tomorrow's at local midnight."""
    tomorrow = today + timedelta(days=1)
    await _schedule_day(session, today, None)
    await _schedule_day(session, tomorrow, local_midnight(tomorrow, tz or await tenant_tz(session)))


async def refresh_today(session: AsyncSession) -> None:
    """After a template write: today's runs now (the day's job may have run already, and its
    dedupe key stops it running again), and the chain re-seeded."""
    tz = await tenant_tz(session)
    today = await local_today(session, tz)
    await materialize(session, today, tz)
    await ensure_schedule(session, today, tz)


DEFAULT_CLOSING = [
    "Cooking equipment off",
    "Walk-in door shut, temperature logged",
    "Food covered, labeled and dated",
    "Surfaces sanitized, floors cleaned",
    "Trash out",
    "Cash counted and locked away",
    "Doors locked, alarm set",
]


async def create_default_template(session: AsyncSession) -> None:
    """A new restaurant starts with an editable closing checklist (every day, due 23:00 local),
    so its first evening already has something to tick off."""
    await crud.create(
        session,
        Template,
        {
            "name": "Closing checklist",
            "days_of_week": list(range(7)),
            "due_minutes": 23 * 60,
            # Same shape as the API's Item: a stable id per item.
            "items": [{"id": str(uuid.uuid4()), "label": label} for label in DEFAULT_CLOSING],
        },
    )
    await refresh_today(session)  # tonight's run exists before the worker picks up the job


async def _next_day(session: AsyncSession, payload: dict[str, Any], error: str = "") -> None:
    tomorrow = date.fromisoformat(payload["date"]) + timedelta(days=1)
    await _schedule_day(session, tomorrow, local_midnight(tomorrow, await tenant_tz(session)))


@jobs.job("checklist_day", on_give_up=_next_day)  # a day that fails for good can't end the chain
async def checklist_day(session: AsyncSession, payload: dict[str, Any]) -> None:
    await materialize(session, date.fromisoformat(payload["date"]))
    await _next_day(session, payload)


@jobs.job("checklist_overdue")
async def checklist_overdue(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Idempotent: alerted_at makes a retried job a no-op."""
    run = await session.get(Run, UUID(payload["run_id"]))
    if run is None or run.completed_at is not None or run.alerted_at is not None:
        return
    state = await run_state(session, run)
    due = run.due_at.astimezone(await tenant_tz(session)).strftime("%H:%M")
    await alerts.notify(
        session,
        "checklist_overdue",
        f"{run.name} not finished",
        f"{state['done']} of {state['total']} items done; it was due at {due}.",
    )
    run.alerted_at = datetime.now(UTC)


async def _names(session: AsyncSession, user_ids: set[UUID]) -> dict[UUID, str]:
    """Who ticked: the part of the email before the @ (users have no display name yet).
    RLS lets the tenant read only its own members, so a removed member shows as nobody."""
    if not user_ids:
        return {}
    rows = await session.execute(
        text("SELECT id, split_part(email, '@', 1) FROM users WHERE id = ANY(:ids)"),
        {"ids": list(user_ids)},
    )
    return {row[0]: row[1] for row in rows}


async def run_state(session: AsyncSession, run: Run) -> dict[str, Any]:
    return (await run_states(session, [run]))[0]


async def run_states(session: AsyncSession, runs: list[Run]) -> list[dict[str, Any]]:
    """Each item's state is its check event with the latest checked_at (tie: highest id).
    Arrival order doesn't matter, so offline phones syncing late can't flip newer state.
    A checked item shows the photo attached to that latest check (photo proof of this check,
    never an older one). Two queries for any number of runs: latest checks, then names."""
    if not runs:
        return []
    latest = await session.execute(
        select(
            Check.run_id,
            Check.item_id,
            Check.checked,
            Check.photo_key,
            Check.checked_at,
            Check.checked_by,
        )
        .where(Check.run_id.in_([r.id for r in runs]))
        .ext(distinct_on(Check.run_id, Check.item_id))
        .order_by(Check.run_id, Check.item_id, Check.checked_at.desc(), Check.id.desc())
    )
    state = {(row.run_id, row.item_id): row for row in latest}
    names = await _names(session, {r.checked_by for r in state.values() if r.checked_by})
    out = []
    for run in runs:
        items = []
        for i in run.items:
            row = state.get((run.id, UUID(i["id"])))
            done = row is not None and row.checked
            items.append(
                {
                    **i,
                    "checked": done,
                    "checked_at": row.checked_at if row and done else None,
                    "checked_by": names.get(row.checked_by)
                    if row and done and row.checked_by
                    else None,
                    "photo_url": storage.presign_get(row.photo_key)
                    if row and done and row.photo_key
                    else None,
                }
            )
        out.append(
            {
                "id": run.id,
                "template_id": run.template_id,
                "name": run.name,
                "business_date": run.business_date,
                "due_at": run.due_at,
                "completed_at": run.completed_at,
                "items": items,
                "done": sum(i["checked"] for i in items),
                "total": len(items),
            }
        )
    return out


async def runs_for(session: AsyncSession, day: date) -> list[dict[str, Any]]:
    runs = await session.scalars(select(Run).where(Run.business_date == day).order_by(Run.due_at))
    return await run_states(session, list(runs))


async def history(session: AsyncSession, cursor: UUID | None, limit: int) -> dict[str, Any]:
    """Past and current runs, most recent business day first; the cursor is the last run id."""
    stmt = select(Run).order_by(Run.business_date.desc(), Run.id.desc()).limit(limit + 1)
    if cursor is not None:
        last = await crud.get_or_404(session, Run, cursor)
        stmt = stmt.where(tuple_(Run.business_date, Run.id) < tuple_(last.business_date, last.id))
    runs = list(await session.scalars(stmt))
    more = len(runs) > limit
    return {
        "items": await run_states(session, runs[:limit]),
        "next_cursor": runs[limit - 1].id if more else None,
    }


async def attach_photo(
    session: AsyncSession, tenant_id: str, check_id: UUID, photo_key: str
) -> dict[str, Any]:
    """Attach (or replace) the photo on a synced check event. Setting the same key again is a
    no-op, so the phone can retry. 404 until the check itself has synced: the phone retries."""
    if not storage.is_photo_key(tenant_id, photo_key):
        raise Problem(422, "object_key must come from POST /v1/checklists/upload-url.")
    check = await crud.get_or_404(session, Check, check_id)
    check.photo_key = photo_key
    return await run_state(session, await crud.get_or_404(session, Run, check.run_id))


async def record_checks(
    session: AsyncSession, run_id: UUID, checks: list[dict[str, Any]], user_id: UUID
) -> dict[str, Any]:
    """Apply a batch of check/uncheck ops from a phone's sync queue. Ops carry client ids,
    so replaying a batch after a timeout changes nothing."""
    run = await crud.get_or_404(session, Run, run_id)
    known = {UUID(i["id"]) for i in run.items}
    if any(c["item_id"] not in known for c in checks):
        raise Problem(422, "item_id is not on this checklist.")
    if checks:
        await session.execute(
            insert(Check)
            .values([{**c, "run_id": run_id, "checked_by": user_id} for c in checks])
            .on_conflict_do_nothing(index_elements=["id"])
        )
    state = await run_state(session, run)
    finished = state["done"] == state["total"]
    if finished:
        # When the phone finished, not when it synced: the latest of the items' latest checks
        # (device time). A phone offline past the due time would otherwise show Late.
        stamps = [i["checked_at"] for i in state["items"]]
        now = datetime.now(UTC)
        # Clamped: a phone whose clock runs ahead must not stamp a completion in the future.
        run.completed_at = min(max(stamps), now) if stamps else run.completed_at or now
    else:
        run.completed_at = None  # an item was unchecked after completion
    state["completed_at"] = run.completed_at
    return state
