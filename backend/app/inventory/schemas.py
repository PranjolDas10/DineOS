from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from app.units import BaseUnit

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
# A stock quantity in the ingredient's base unit (g, ml or each).
Qty = Annotated[Decimal, Field(ge=0, description="In the ingredient's base unit")]
Phone = Annotated[str, StringConstraints(strip_whitespace=True, max_length=50)]


class SupplierCreate(BaseModel):
    id: UUID | None = None
    name: Name
    phone: Phone | None = None


class SupplierUpdate(BaseModel):
    name: Name | None = None
    phone: Phone | None = None


class SupplierOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    phone: str | None
    version: int
    created_at: datetime
    updated_at: datetime


class IngredientCreate(BaseModel):
    id: UUID | None = None
    name: Name
    base_unit: BaseUnit
    default_supplier_id: UUID | None = None
    par_level: Qty | None = None
    reorder_point: Qty | None = None


class IngredientUpdate(BaseModel):
    # No base_unit: existing prices' pack_qty (and later recipe quantities) are in the old unit.
    name: Name | None = None
    default_supplier_id: UUID | None = None
    par_level: Qty | None = None
    reorder_point: Qty | None = None


class IngredientOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    base_unit: BaseUnit
    default_supplier_id: UUID | None
    par_level: Decimal | None
    reorder_point: Decimal | None
    version: int
    created_at: datetime
    updated_at: datetime


class PriceCreate(BaseModel):
    id: UUID | None = None
    supplier_id: UUID | None = None
    pack_qty: Annotated[Decimal, Field(gt=0, description="Pack size in the ingredient's base unit")]
    pack_price_cents: Annotated[int, Field(ge=0)]
    observed_at: AwareDatetime | None = None


class PriceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    ingredient_id: UUID
    supplier_id: UUID | None
    pack_qty: Decimal
    pack_price_cents: int
    observed_at: datetime
    created_at: datetime


StockStatus = Literal["ok", "low", "out", "untracked"]


class StockLevelOut(BaseModel):
    ingredient_id: UUID
    name: str
    base_unit: BaseUnit
    on_hand: Annotated[Decimal | None, Field(description="null = never counted or moved")]
    par_level: Decimal | None
    reorder_point: Decimal | None
    status: StockStatus
    counted_at: datetime | None


class MovementIn(BaseModel):
    """A stock change entered on a device. The client's UUIDv7 id makes a retried sync a no-op.
    Counts go to /v1/stock/counts and sale usage is posted by the server, so neither is here."""

    id: UUID
    ingredient_id: UUID
    kind: Literal["receipt", "waste", "transfer"]
    delta: Annotated[Decimal, Field(description="Signed, in the base unit; waste is negative")]
    occurred_at: AwareDatetime
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None

    @model_validator(mode="after")
    def sign_matches_kind(self) -> Self:
        if self.delta == 0:
            raise ValueError("delta can't be 0")
        if self.kind == "waste" and self.delta > 0:
            raise ValueError("waste takes stock away, so its delta is negative")
        if self.kind == "receipt" and self.delta < 0:
            raise ValueError("a receipt adds stock, so its delta is positive")
        return self


class MovementsIn(BaseModel):
    movements: Annotated[list[MovementIn], Field(min_length=1, max_length=500)]


class CountIn(BaseModel):
    id: UUID
    ingredient_id: UUID
    counted_qty: Qty
    counted_at: AwareDatetime
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None


class CountsIn(BaseModel):
    counts: Annotated[list[CountIn], Field(min_length=1, max_length=500)]


class MovementOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    ingredient_id: UUID
    kind: Literal["count_adjust", "receipt", "sale_usage", "waste", "transfer"]
    delta: Decimal
    counted_qty: Decimal | None
    occurred_at: datetime
    ref_id: UUID | None
    note: str | None
    created_at: datetime
