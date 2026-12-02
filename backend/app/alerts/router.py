from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Response
from pydantic import BaseModel
from sqlalchemy import text

from app.api import Limit, Problem
from app.auth.service import MANAGERS, Claims, TenantSession

router = APIRouter(prefix="/v1/alerts", tags=["alerts"])
PRICE_ALERT = "price_change"


class AlertOut(BaseModel):
    id: UUID
    kind: str
    title: str
    body: str
    read_at: datetime | None
    created_at: datetime


class AlertList(BaseModel):
    items: list[AlertOut]


@router.get("", response_model=AlertList)
async def list_alerts(
    session: TenantSession, claims: Claims, unread: bool = False, limit: Limit = 50
) -> Any:
    """Newest first. Staff don't see price alerts (they carry costs).
    ponytail: no cursor; the Today screen shows the latest few."""
    where = ["read_at IS NULL"] if unread else []
    if claims["role"] not in MANAGERS:
        where.append(f"kind <> '{PRICE_ALERT}'")
    rows = await session.execute(
        text(
            "SELECT id, kind, title, body, read_at, created_at FROM alerts"
            + (" WHERE " + " AND ".join(where) if where else "")
            + " ORDER BY id DESC LIMIT :n"
        ),
        {"n": limit},
    )
    return {"items": [dict(row._mapping) for row in rows]}


class UnreadCount(BaseModel):
    unread: int


@router.get("/unread-count", response_model=UnreadCount)
async def unread_count(session: TenantSession, claims: Claims) -> Any:
    """The badge in the layout: a number, not a page of alerts to count. Same visibility rule
    as the list (staff don't see price alerts)."""
    sql = "SELECT count(*) FROM alerts WHERE read_at IS NULL"
    if claims["role"] not in MANAGERS:
        sql += f" AND kind <> '{PRICE_ALERT}'"
    return {"unread": await session.scalar(text(sql))}


@router.post("/{alert_id}/read", status_code=204)
async def mark_read(alert_id: UUID, session: TenantSession) -> Response:
    """Idempotent: marking an already-read alert keeps its first read time."""
    found = await session.scalar(
        text("UPDATE alerts SET read_at = coalesce(read_at, now()) WHERE id = :id RETURNING id"),
        {"id": alert_id},
    )
    if found is None:
        raise Problem(404, "Alert not found.")
    return Response(status_code=204)
