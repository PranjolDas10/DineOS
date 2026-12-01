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

Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
# A stock quantity in the ingredient's base unit (g, ml or each).
Qty = Annotated[Decimal, Field(ge=0, description="In the ingredient's base unit")]
Phone = Annotated[str, StringConstraints(strip_whitespace=True, max_length=50)]
ContactName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Email = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=200, pattern=r"^[^@\s]+@[^@\s]+$")
]
# Where it lives in the kitchen; Android Count groups by it. 'other' = not sorted yet.
StorageArea = Literal["walk_in", "freezer", "dry", "bar", "other"]


def _not_null(model: BaseModel, *names: str) -> None:
    """Fields that are NOT NULL in the table: leaving one out is fine, sending null is not."""
    for name in names:
        if name in model.model_fields_set and getattr(model, name) is None:
            raise ValueError(f"{name} can't be null")


class SupplierCreate(BaseModel):
    id: UUID | None = None
    name: Name
    phone: Phone | None = None
    contact_name: ContactName | None = None
    email: Email | None = None


class SupplierUpdate(BaseModel):
    name: Name | None = None
    phone: Phone | None = None
    contact_name: ContactName | None = None
    email: Email | None = None
    archived: bool | None = None  # true = archive, false = restore; omitted = unchanged

    @model_validator(mode="after")
    def archived_not_null(self) -> Self:
        _not_null(self, "name", "archived")
        return self


class SupplierOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    phone: str | None
    contact_name: str | None
    email: str | None
    archived_at: datetime | None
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
    storage_area: StorageArea = "other"


class IngredientUpdate(BaseModel):
    # No base_unit: existing prices' pack_qty (and later recipe quantities) are in the old unit.
    name: Name | None = None
    default_supplier_id: UUID | None = None
    par_level: Qty | None = None
    reorder_point: Qty | None = None
    storage_area: StorageArea | None = None  # omit to leave it unchanged; null is refused
    archived: bool | None = None  # true = archive, false = restore; omitted = unchanged

    @model_validator(mode="after")
    def not_null(self) -> Self:
        _not_null(self, "name", "storage_area", "archived")
        return self


class IngredientOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    base_unit: BaseUnit
    default_supplier_id: UUID | None
    par_level: Decimal | None
    reorder_point: Decimal | None
    storage_area: StorageArea
    archived_at: datetime | None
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
    storage_area: StorageArea
    on_hand: Annotated[Decimal | None, Field(description="null = never counted or moved")]
    par_level: Decimal | None
    reorder_point: Decimal | None
    status: StockStatus
    counted_at: datetime | None


class OrderLineOut(BaseModel):
    """One ingredient to reorder. Quantities are in the base unit. With a known pack size
    (from the latest price), `packs` whole packs of `pack_qty` make `order_qty`; without one,
    packs is null and order_qty is the exact shortfall."""

    ingredient_id: UUID
    name: str
    base_unit: BaseUnit
    status: StockStatus
    on_hand: Decimal
    par_level: Decimal
    needed: Annotated[Decimal, Field(description="par_level minus on hand (on hand floored at 0)")]
    pack_qty: Decimal | None
    pack_price_cents: int | None
    packs: int | None
    order_qty: Decimal
    cost_cents: Annotated[int | None, Field(description="packs x pack_price_cents")]


class SupplierOrderOut(BaseModel):
    supplier_id: Annotated[UUID | None, Field(description="null = ingredients with no supplier")]
    supplier_name: str | None
    phone: str | None
    lines: list[OrderLineOut]
    cost_cents: Annotated[int, Field(description="Sum of the lines with a known pack price")]


class MovementIn(BaseModel):
    """A stock change entered on a device. The client's UUIDv7 id makes a retried sync a no-op.
    Counts go to /v1/stock/counts, waste to /v1/waste (it needs a reason), and sale usage is
    posted by the server, so none of those is here."""

    id: UUID
    ingredient_id: UUID
    kind: Literal["receipt", "transfer"]
    delta: Annotated[Decimal, Field(description="Signed, in the base unit")]
    occurred_at: AwareDatetime
    note: Note | None = None

    @model_validator(mode="after")
    def sign_matches_kind(self) -> Self:
        if self.delta == 0:
            raise ValueError("delta can't be 0")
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
    note: Note | None = None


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


WasteReason = Literal["spoiled", "dropped", "overcooked", "expired", "other"]


class WasteIn(BaseModel):
    """Food thrown away, logged on a device. The client's UUIDv7 id makes a retried sync a
    no-op. photo_key comes from POST /v1/waste/upload-url, uploaded before this is sent."""

    id: UUID
    ingredient_id: UUID
    quantity: Annotated[Decimal, Field(gt=0, description="Thrown away, in the base unit")]
    reason: WasteReason
    note: Note | None = None
    photo_key: Annotated[str, StringConstraints(max_length=200)] | None = None
    occurred_at: AwareDatetime

    @model_validator(mode="after")
    def other_needs_note(self) -> Self:
        if self.reason == "other" and not self.note:
            raise ValueError('reason "other" needs a note')
        return self


class WastesIn(BaseModel):
    entries: Annotated[list[WasteIn], Field(min_length=1, max_length=500)]


class WasteOut(BaseModel):
    id: UUID
    ingredient_id: UUID
    ingredient_name: str
    base_unit: BaseUnit
    quantity: Decimal
    reason: WasteReason
    note: str | None
    occurred_at: datetime
    cost_cents: Annotated[
        int | None, Field(description="At the price current when it happened; null = no price")
    ]
    photo_url: Annotated[str | None, Field(description="Presigned, short-lived")]
    created_at: datetime
