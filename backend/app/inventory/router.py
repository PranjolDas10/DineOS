from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from sqlalchemy import func

from app import crud, jobs, storage
from app.api import Limit, Page, etag, if_match
from app.auth.service import Claims, Managers, TenantSession
from app.inventory import service
from app.inventory.models import Ingredient, IngredientPrice, StockMovement, Supplier
from app.inventory.schemas import (
    CountsIn,
    IngredientCreate,
    IngredientOut,
    IngredientUpdate,
    MovementOut,
    MovementsIn,
    PriceCreate,
    PriceOut,
    StockLevelOut,
    SupplierCreate,
    SupplierOrderOut,
    SupplierOut,
    SupplierUpdate,
    WasteOut,
    WastesIn,
)

router = APIRouter(prefix="/v1", tags=["inventory"])
IfMatch = Annotated[int, Depends(if_match)]


def _archive(values: dict[str, Any]) -> dict[str, Any]:
    """The API says archived true/false; the table stores when."""
    if "archived" in values:
        values["archived_at"] = func.now() if values.pop("archived") else None
    return values


@router.post("/suppliers", status_code=201, response_model=SupplierOut, dependencies=[Managers])
async def create_supplier(body: SupplierCreate, session: TenantSession, response: Response) -> Any:
    row = await crud.create(session, Supplier, body.model_dump(exclude_none=True))
    response.headers["ETag"] = etag(row.version)
    return row


@router.get("/suppliers", response_model=Page[SupplierOut])
async def list_suppliers(
    session: TenantSession,
    cursor: UUID | None = None,
    limit: Limit = 50,
    include_archived: bool = False,
) -> Any:
    where = [] if include_archived else [Supplier.archived_at.is_(None)]
    return await crud.page(session, Supplier, cursor, limit, *where)


@router.get("/suppliers/{supplier_id}", response_model=SupplierOut)
async def get_supplier(supplier_id: UUID, session: TenantSession, response: Response) -> Any:
    row = await crud.get_or_404(session, Supplier, supplier_id)
    response.headers["ETag"] = etag(row.version)
    return row


@router.patch("/suppliers/{supplier_id}", response_model=SupplierOut, dependencies=[Managers])
async def update_supplier(
    supplier_id: UUID,
    body: SupplierUpdate,
    version: IfMatch,
    session: TenantSession,
    response: Response,
) -> Any:
    values = _archive(body.model_dump(exclude_unset=True))
    row = await crud.update_versioned(session, Supplier, supplier_id, version, values)
    response.headers["ETag"] = etag(row.version)
    return row


@router.post("/ingredients", status_code=201, response_model=IngredientOut, dependencies=[Managers])
async def create_ingredient(
    body: IngredientCreate, session: TenantSession, response: Response
) -> Any:
    row = await crud.create(session, Ingredient, body.model_dump(exclude_none=True))
    response.headers["ETag"] = etag(row.version)
    return row


@router.get("/ingredients", response_model=Page[IngredientOut])
async def list_ingredients(
    session: TenantSession,
    cursor: UUID | None = None,
    limit: Limit = 50,
    include_archived: bool = False,
) -> Any:
    where = [] if include_archived else [Ingredient.archived_at.is_(None)]
    return await crud.page(session, Ingredient, cursor, limit, *where)


@router.get("/ingredients/{ingredient_id}", response_model=IngredientOut)
async def get_ingredient(ingredient_id: UUID, session: TenantSession, response: Response) -> Any:
    row = await crud.get_or_404(session, Ingredient, ingredient_id)
    response.headers["ETag"] = etag(row.version)
    return row


@router.patch("/ingredients/{ingredient_id}", response_model=IngredientOut, dependencies=[Managers])
async def update_ingredient(
    ingredient_id: UUID,
    body: IngredientUpdate,
    version: IfMatch,
    session: TenantSession,
    response: Response,
) -> Any:
    values = _archive(body.model_dump(exclude_unset=True))
    row = await crud.update_versioned(session, Ingredient, ingredient_id, version, values)
    if "reorder_point" in values:  # a new reorder point can cross the stock either way
        await jobs.enqueue(session, "check_stock", {"ingredient_ids": [str(ingredient_id)]})
    response.headers["ETag"] = etag(row.version)
    return row


@router.post(
    "/ingredients/{ingredient_id}/prices",
    status_code=201,
    response_model=PriceOut,
    dependencies=[Managers],
)
async def add_price(ingredient_id: UUID, body: PriceCreate, session: TenantSession) -> Any:
    await crud.get_or_404(session, Ingredient, ingredient_id)
    values = {**body.model_dump(exclude_none=True), "ingredient_id": ingredient_id}
    return await crud.create(session, IngredientPrice, values)


@router.get(
    "/ingredients/{ingredient_id}/prices", response_model=Page[PriceOut], dependencies=[Managers]
)
async def list_prices(
    ingredient_id: UUID, session: TenantSession, cursor: UUID | None = None, limit: Limit = 50
) -> Any:
    await crud.get_or_404(session, Ingredient, ingredient_id)
    where = IngredientPrice.ingredient_id == ingredient_id
    return await crud.page(session, IngredientPrice, cursor, limit, where)


@router.get("/stock", response_model=list[StockLevelOut])
async def list_stock(session: TenantSession) -> Any:
    """On hand for every ingredient, by name, with status ok / low / out / untracked."""
    # ponytail: unpaginated; a kitchen stocks ~100 ingredients. Page it if that stops being true.
    return await service.stock_levels(session)


@router.get(
    "/stock/suggested-orders", response_model=list[SupplierOrderOut], dependencies=[Managers]
)
async def suggested_orders(session: TenantSession) -> Any:
    """What to order from each supplier to bring stock back to par, in whole packs. Nothing
    is saved: the manager edits the quantities and sends the order as text."""
    return await service.suggested_orders(session)


@router.post("/stock/movements", response_model=list[MovementOut])
async def record_stock_movements(body: MovementsIn, session: TenantSession) -> Any:
    """Append a batch of movements. Idempotent by each movement's id: resending a batch
    (an offline phone retrying) returns the stored rows and adds nothing."""
    return await service.record_movements(session, [m.model_dump() for m in body.movements])


@router.post("/stock/counts", response_model=list[MovementOut])
async def record_stock_counts(body: CountsIn, session: TenantSession) -> Any:
    """Record shelf counts. The server turns each into a correction (delta) against what it
    had on hand at the count's time. Idempotent by id."""
    return await service.record_counts(session, [c.model_dump() for c in body.counts])


@router.get("/stock/movements", response_model=Page[MovementOut])
async def list_stock_movements(
    session: TenantSession,
    ingredient_id: UUID | None = None,
    cursor: UUID | None = None,
    limit: Limit = 50,
) -> Any:
    """Movement history, newest first, optionally for one ingredient."""
    where = [] if ingredient_id is None else [StockMovement.ingredient_id == ingredient_id]
    return await crud.page(session, StockMovement, cursor, limit, *where, newest_first=True)


def _with_photo_url(entry: dict[str, Any]) -> dict[str, Any]:
    key = entry.pop("photo_key")
    return {**entry, "photo_url": storage.presign_get(key) if key else None}


@router.post("/waste/upload-url", response_model=storage.UploadUrlOut)
async def waste_upload_url(body: storage.UploadUrlIn, claims: Claims) -> Any:
    """Optional photo for a waste entry: PUT it to the returned URL, then send its object_key
    as the entry's photo_key."""
    return storage.photo_upload(claims["tid"], body.content_type)


@router.post("/waste", response_model=list[WasteOut])
async def record_waste(body: WastesIn, claims: Claims, session: TenantSession) -> Any:
    """Log thrown-away food. Takes it off stock and posts its cost to the ledger as a waste
    expense. Idempotent by each entry's id, so an offline phone can resend a batch."""
    entries = [e.model_dump() for e in body.entries]
    return [_with_photo_url(w) for w in await service.record_waste(session, claims["tid"], entries)]


@router.get("/waste", response_model=Page[WasteOut])
async def list_waste(session: TenantSession, cursor: UUID | None = None, limit: Limit = 50) -> Any:
    """The waste log, newest first, with cost and a short-lived photo URL."""
    rows = await service.waste_entries(session, cursor=cursor, limit=limit + 1)
    more = len(rows) > limit
    return {
        "items": [_with_photo_url(w) for w in rows[:limit]],
        "next_cursor": rows[limit - 1]["id"] if more else None,
    }
