from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Response

from app import crud, jobs
from app.api import Limit, Page, etag, if_match
from app.auth.service import TenantSession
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
    SupplierOut,
    SupplierUpdate,
)

router = APIRouter(prefix="/v1", tags=["inventory"])
IfMatch = Annotated[int, Depends(if_match)]


@router.post("/suppliers", status_code=201, response_model=SupplierOut)
async def create_supplier(body: SupplierCreate, session: TenantSession, response: Response) -> Any:
    row = await crud.create(session, Supplier, body.model_dump(exclude_none=True))
    response.headers["ETag"] = etag(row.version)
    return row


@router.get("/suppliers", response_model=Page[SupplierOut])
async def list_suppliers(
    session: TenantSession, cursor: UUID | None = None, limit: Limit = 50
) -> Any:
    return await crud.page(session, Supplier, cursor, limit)


@router.get("/suppliers/{supplier_id}", response_model=SupplierOut)
async def get_supplier(supplier_id: UUID, session: TenantSession, response: Response) -> Any:
    row = await crud.get_or_404(session, Supplier, supplier_id)
    response.headers["ETag"] = etag(row.version)
    return row


@router.patch("/suppliers/{supplier_id}", response_model=SupplierOut)
async def update_supplier(
    supplier_id: UUID,
    body: SupplierUpdate,
    version: IfMatch,
    session: TenantSession,
    response: Response,
) -> Any:
    values = body.model_dump(exclude_unset=True)
    row = await crud.update_versioned(session, Supplier, supplier_id, version, values)
    response.headers["ETag"] = etag(row.version)
    return row


@router.post("/ingredients", status_code=201, response_model=IngredientOut)
async def create_ingredient(
    body: IngredientCreate, session: TenantSession, response: Response
) -> Any:
    row = await crud.create(session, Ingredient, body.model_dump(exclude_none=True))
    response.headers["ETag"] = etag(row.version)
    return row


@router.get("/ingredients", response_model=Page[IngredientOut])
async def list_ingredients(
    session: TenantSession, cursor: UUID | None = None, limit: Limit = 50
) -> Any:
    return await crud.page(session, Ingredient, cursor, limit)


@router.get("/ingredients/{ingredient_id}", response_model=IngredientOut)
async def get_ingredient(ingredient_id: UUID, session: TenantSession, response: Response) -> Any:
    row = await crud.get_or_404(session, Ingredient, ingredient_id)
    response.headers["ETag"] = etag(row.version)
    return row


@router.patch("/ingredients/{ingredient_id}", response_model=IngredientOut)
async def update_ingredient(
    ingredient_id: UUID,
    body: IngredientUpdate,
    version: IfMatch,
    session: TenantSession,
    response: Response,
) -> Any:
    values = body.model_dump(exclude_unset=True)
    row = await crud.update_versioned(session, Ingredient, ingredient_id, version, values)
    if "reorder_point" in values:  # a new reorder point can cross the stock either way
        await jobs.enqueue(session, "check_stock", {"ingredient_ids": [str(ingredient_id)]})
    response.headers["ETag"] = etag(row.version)
    return row


@router.post("/ingredients/{ingredient_id}/prices", status_code=201, response_model=PriceOut)
async def add_price(ingredient_id: UUID, body: PriceCreate, session: TenantSession) -> Any:
    await crud.get_or_404(session, Ingredient, ingredient_id)
    values = {**body.model_dump(exclude_none=True), "ingredient_id": ingredient_id}
    return await crud.create(session, IngredientPrice, values)


@router.get("/ingredients/{ingredient_id}/prices", response_model=Page[PriceOut])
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
    """Movement history, oldest first, optionally for one ingredient."""
    where = [] if ingredient_id is None else [StockMovement.ingredient_id == ingredient_id]
    return await crud.page(session, StockMovement, cursor, limit, *where)
