"""Receipt ingestion: register an uploaded photo, then parse it in a background job."""

import asyncio
import hashlib
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import delete, insert, text
from sqlalchemy.ext.asyncio import AsyncSession

from app import crud, jobs, storage
from app.alerts import service as alerts
from app.api import Problem
from app.config import settings
from app.receipts import extractor
from app.receipts.models import Receipt, ReceiptLine

# What one parse costs before we know (a phone photo plus the extraction, Haiku); the real
# numbers replace it once the receipt is parsed. TBD — measure from the eval harness.
EST_TOKENS_PER_PARSE = 3_000
WARN_AT = 0.8  # alert the owner once usage crosses this share of either limit


async def parse_usage(session: AsyncSession) -> tuple[int, int]:
    """(parses started: scans plus retries, tokens used or estimated) this calendar month, for
    this tenant."""
    row = (
        await session.execute(
            text(
                "SELECT coalesce(sum(parses), 0) AS parses,"
                " coalesce(sum(CASE WHEN status = 'uploaded' THEN :est"
                " ELSE coalesce(input_tokens, 0) + coalesce(output_tokens, 0) END), 0) AS tokens"
                " FROM receipts WHERE created_at >= date_trunc('month', now(), 'UTC')"
            ),
            {"est": EST_TOKENS_PER_PARSE},
        )
    ).one()
    return int(row.parses), int(row.tokens)


def _share(parses: int, tokens: int) -> float:
    return max(
        parses / settings.receipt_parses_per_month, tokens / settings.receipt_tokens_per_month
    )


async def _spend_one_parse(session: AsyncSession) -> None:
    """Refuse a parse over this month's budget; warn the owner once a month at WARN_AT."""
    # One registration at a time per restaurant (until commit), so two at once can't both
    # take the last scan.
    await session.execute(
        text(
            "SELECT pg_advisory_xact_lock("
            "hashtextextended('receipt-budget:' || current_tenant_id()::text, 0))"
        )
    )
    parses, tokens = await parse_usage(session)
    before = _share(parses, tokens)
    after = _share(parses + 1, tokens + EST_TOKENS_PER_PARSE)
    if after > 1:
        now = datetime.now(UTC)
        first = datetime(now.year + now.month // 12, now.month % 12 + 1, 1, tzinfo=UTC)
        raise Problem(
            429,
            "This restaurant has used this month's receipt scanning. It starts again on the 1st.",
            {"Retry-After": str(int((first - now).total_seconds()) + 1)},
        )
    warned = await session.scalar(
        text(
            "SELECT 1 FROM alerts WHERE kind = 'receipt_budget'"
            " AND created_at >= date_trunc('month', now(), 'UTC') LIMIT 1"
        )
    )
    if before < WARN_AT <= after and not warned:
        await alerts.notify(
            session,
            "receipt_budget",
            "Receipt scanning is nearly used up",
            f"{parses + 1} of {settings.receipt_parses_per_month} scans used this month."
            " Scanning stops at the limit and starts again on the 1st.",
        )


async def create_receipt(session: AsyncSession, tenant_id: str, values: dict[str, Any]) -> Receipt:
    """Register an uploaded photo and enqueue its parse job in the same transaction."""
    key = values["object_key"]
    if not storage.is_photo_key(tenant_id, key):
        raise Problem(422, "object_key must come from POST /v1/receipts/upload-url.")
    if "id" in values and (existing := await session.get(Receipt, values["id"])):
        return existing  # retried request: don't enqueue a second parse
    await _spend_one_parse(session)
    receipt = await crud.create(session, Receipt, values)
    await jobs.enqueue(session, "parse_receipt", {"receipt_id": str(receipt.id)})
    return receipt


# What the owner reads when every attempt failed; the real error stays in jobs.last_error.
GAVE_UP = "Couldn't reach the receipt reader. Try again in a few minutes."


async def _gave_up(session: AsyncSession, payload: dict[str, Any], error: str) -> None:
    """Last attempt failed (no API key, the model was down for the whole backoff): say so,
    so the phone and the web stop showing "Reading..." and offer a retry."""
    receipt = await session.get(Receipt, UUID(payload["receipt_id"]))
    if receipt is not None and receipt.status == "uploaded":
        receipt.status, receipt.failure_reason = "failed", GAVE_UP
        receipt.version += 1
        receipt.updated_at = datetime.now(UTC)


async def retry_receipt(session: AsyncSession, receipt_id: UUID) -> Receipt:
    """Parse a failed receipt again. Idempotent: a receipt already waiting is left as it is.
    Counts against the month's budget like a new scan (it is another model call)."""
    receipt = await crud.get_or_404(session, Receipt, receipt_id)
    if receipt.status == "uploaded":
        return receipt
    if receipt.status != "failed":
        raise Problem(
            409, f"This receipt is {receipt.status}; only one that failed can be retried."
        )
    await _spend_one_parse(session)
    receipt.status, receipt.failure_reason = "uploaded", None
    receipt.parses += 1
    receipt.version += 1
    receipt.updated_at = datetime.now(UTC)
    await jobs.enqueue(session, "parse_receipt", {"receipt_id": str(receipt.id)})
    return receipt


@jobs.job("parse_receipt", on_give_up=_gave_up)
async def parse_receipt(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Idempotent: re-running replaces this receipt's lines, and the cache makes the rerun free."""
    receipt = await session.get(Receipt, UUID(payload["receipt_id"]))
    if receipt is None or receipt.status == "confirmed":
        return  # gone, or already reviewed: never overwrite the owner's corrections
    media = storage.media_type(receipt.object_key)
    try:
        image = await asyncio.to_thread(
            storage.get_bytes, receipt.object_key, storage.PHOTO_MAX_BYTES, media
        )
        result = await _extract_cached(session, image, media)
    except (storage.Rejected, extractor.Unreadable) as exc:
        receipt.status, receipt.failure_reason = "failed", str(exc)  # permanent: no retry
        return

    found = result.extraction
    await session.execute(delete(ReceiptLine).where(ReceiptLine.receipt_id == receipt.id))
    if found.lines:
        await session.execute(
            insert(ReceiptLine),
            [
                {
                    "receipt_id": receipt.id,
                    "position": i,
                    "description": line.description,
                    "quantity": Decimal(str(line.quantity)),  # via str: no binary-float digits
                    "unit": line.unit,
                    "unit_price_cents": line.unit_price_cents,
                    "line_total_cents": line.line_total_cents,
                    "confidence": Decimal(str(line.confidence)),
                }
                for i, line in enumerate(found.lines)
            ],
        )
    receipt.supplier_name = found.supplier_name
    receipt.receipt_date = _iso_date(found.receipt_date)
    receipt.total_cents = found.total_cents
    receipt.model, receipt.prompt_version = result.model, extractor.PROMPT_VERSION
    receipt.input_tokens, receipt.output_tokens = result.input_tokens, result.output_tokens
    receipt.status, receipt.failure_reason = "parsed", None
    receipt.version += 1
    receipt.updated_at = datetime.now(UTC)


async def _extract_cached(session: AsyncSession, image: bytes, mt: str) -> extractor.Result:
    if extractor.fake_enabled():  # local dev without a key; never reads or fills the cache
        return extractor.fake_result(settings.receipt_model)
    key = {
        "h": hashlib.sha256(image).digest(),
        "m": settings.receipt_model,
        "v": extractor.PROMPT_VERSION,
    }
    cached = (
        await session.execute(
            text(
                "SELECT result::text AS result, input_tokens, output_tokens FROM extraction_cache"
                " WHERE content_sha256 = :h AND model = :m AND prompt_version = :v"
            ),
            key,
        )
    ).one_or_none()
    if cached is not None:
        found = extractor.Extraction.model_validate_json(cached.result)
        return extractor.Result(
            found, settings.receipt_model, cached.input_tokens, cached.output_tokens
        )

    result = await extractor.extract(image, mt, settings.receipt_model)
    await session.execute(
        text(
            "INSERT INTO extraction_cache"
            " (content_sha256, model, prompt_version, result, input_tokens, output_tokens)"
            " VALUES (:h, :m, :v, CAST(:r AS jsonb), :i, :o) ON CONFLICT DO NOTHING"
        ),
        {
            **key,
            "r": result.extraction.model_dump_json(),
            "i": result.input_tokens,
            "o": result.output_tokens,
        },
    )
    return result


def _iso_date(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None  # unreadable date: leave it for the owner to fill in


async def has_confirmed(session: AsyncSession) -> bool:
    return bool(
        await session.scalar(
            text("SELECT EXISTS (SELECT 1 FROM receipts WHERE status = 'confirmed')")
        )
    )
