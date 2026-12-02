from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, StringConstraints, computed_field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import crud, ratelimit, storage
from app.api import Limit, Page, etag, if_match
from app.auth.service import Claims, Managers, TenantSession
from app.receipts import review, service
from app.receipts.models import Receipt, ReceiptLine

router = APIRouter(prefix="/v1/receipts", tags=["receipts"])
# Staff scan (upload + create). Reading totals and confirming prices is owners' and managers'.


class ReceiptCreate(BaseModel):
    id: UUID | None = None
    object_key: Annotated[str, StringConstraints(max_length=200)]


class ReceiptOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    status: str
    supplier_name: str | None
    receipt_date: date | None
    total_cents: int | None
    model: str | None
    prompt_version: str | None
    input_tokens: int | None
    output_tokens: int | None
    failure_reason: str | None
    version: int
    created_at: datetime
    updated_at: datetime


class ReceiptLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    position: int
    description: str
    quantity: Decimal
    unit: str
    unit_price_cents: int | None
    line_total_cents: int
    confidence: Decimal
    ingredient_id: UUID | None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def needs_review(self) -> bool:
        """Low confidence: the UI asks for an explicit check instead of one-tap accept."""
        return self.confidence < review.CONFIDENCE_THRESHOLD


class ReceiptDetail(ReceiptOut):
    photo_url: str  # presigned, expires like an upload URL; fetch the detail again for a new one
    lines: list[ReceiptLineOut]


@router.post("/upload-url", response_model=storage.UploadUrlOut)
async def receipt_upload_url(body: storage.UploadUrlIn, claims: Claims) -> Any:
    """Step 1: get a short-lived URL, then PUT the photo straight to storage with the same
    Content-Type. The API never handles image bytes."""
    return storage.photo_upload(claims["tid"], body.content_type)


@router.post("", status_code=201, response_model=ReceiptOut)
async def create_receipt(
    body: ReceiptCreate, claims: Claims, session: TenantSession, response: Response
) -> Any:
    """Step 2: after the upload succeeds, register it. Parsing starts in the background.
    Limited per person (ratelimit.RECEIPT_USER) and per restaurant per month (429 when the
    month's scans are used up; Retry-After says when they start again)."""
    await ratelimit.check(ratelimit.RECEIPT_USER, claims["sub"])
    values = body.model_dump(exclude_none=True)
    row = await service.create_receipt(session, claims["tid"], values)
    response.headers["ETag"] = etag(row.version)
    return row


@router.get("", response_model=Page[ReceiptOut], dependencies=[Managers])
async def list_receipts(
    session: TenantSession, cursor: UUID | None = None, limit: Limit = 50
) -> Any:
    """Newest first; pass `next_cursor` back as `cursor` for the next, older page."""
    return await crud.page(session, Receipt, cursor, limit, newest_first=True)


@router.get("/{receipt_id}", response_model=ReceiptDetail, dependencies=[Managers])
async def get_receipt(receipt_id: UUID, session: TenantSession, response: Response) -> Any:
    receipt = await crud.get_or_404(session, Receipt, receipt_id)
    response.headers["ETag"] = etag(receipt.version)
    return await _detail(session, receipt)


@router.post("/{receipt_id}/retry", response_model=ReceiptOut, dependencies=[Managers])
async def retry_receipt(
    receipt_id: UUID, claims: Claims, session: TenantSession, response: Response
) -> Any:
    """Parse a `failed` receipt again (status back to `uploaded`). A receipt that is already
    waiting is returned unchanged, so a double tap is harmless; parsed or confirmed is 409."""
    await ratelimit.check(ratelimit.RECEIPT_USER, claims["sub"])
    receipt = await service.retry_receipt(session, receipt_id)
    response.headers["ETag"] = etag(receipt.version)
    return receipt


@router.post("/{receipt_id}/confirm", response_model=ReceiptDetail, dependencies=[Managers])
async def confirm_receipt(
    receipt_id: UUID,
    body: review.ConfirmIn,
    version: Annotated[int, Depends(if_match)],
    session: TenantSession,
    response: Response,
) -> Any:
    """Owner-reviewed values become prices and an eval label. Every line must be decided."""
    receipt = await review.confirm(session, receipt_id, version, body)
    response.headers["ETag"] = etag(receipt.version)
    return await _detail(session, receipt)


async def _detail(session: AsyncSession, receipt: Receipt) -> dict[str, Any]:
    stmt = select(ReceiptLine).where(ReceiptLine.receipt_id == receipt.id)
    lines = (await session.scalars(stmt.order_by(ReceiptLine.position))).all()
    return {
        **ReceiptOut.model_validate(receipt).model_dump(),
        "photo_url": storage.presign_get(receipt.object_key),
        "lines": lines,
    }
