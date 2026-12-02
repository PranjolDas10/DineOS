from typing import Any, Literal

from fastapi import APIRouter, Response
from pydantic import BaseModel

from app.auth import service as auth
from app.auth.service import Managers, TenantSession
from app.onboarding import service

router = APIRouter(prefix="/v1/onboarding", tags=["onboarding"], dependencies=[Managers])

StepKey = Literal["basics", "sales", "menu", "costed", "receipts", "team", "count"]


class Step(BaseModel):
    key: StepKey
    done: bool


class Onboarding(BaseModel):
    # In the recommended order: basics, sales (CSV or a channel, with its fee), menu (no
    # unmatched sales), costed (top 80% of revenue), receipts, team, count (and par levels).
    steps: list[Step]
    done: int
    dismissed: bool
    # Delivery channels with sales but no fee: their commission counts as 0 until one is set.
    channels_missing_fee: list[str]
    unmatched_items: int
    # Share of the last 28 days' revenue from dishes with a full recipe cost; null = no sales.
    costed_share: float | None


@router.get("", response_model=Onboarding)
async def onboarding(session: TenantSession) -> Any:
    return await service.progress(session)


@router.post("/dismiss", status_code=204)
async def dismiss(session: TenantSession) -> Response:
    """Hide the first-run checklist for everyone in this restaurant. Idempotent."""
    await auth.dismiss_onboarding(session)
    return Response(status_code=204)
