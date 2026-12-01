from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy.orm import Mapped, mapped_column

from app.db import Entity, Versioned
from app.units import BaseUnit, base_unit_type


class Supplier(Versioned):
    __tablename__ = "suppliers"
    name: Mapped[str]
    phone: Mapped[str | None]
    contact_name: Mapped[str | None]
    email: Mapped[str | None]
    archived_at: Mapped[datetime | None]


class Ingredient(Versioned):
    __tablename__ = "ingredients"
    name: Mapped[str]
    base_unit: Mapped[BaseUnit] = mapped_column(base_unit_type)
    default_supplier_id: Mapped[UUID | None]
    par_level: Mapped[Decimal | None]
    reorder_point: Mapped[Decimal | None]
    storage_area: Mapped[str]
    archived_at: Mapped[datetime | None]


class IngredientPrice(Entity):
    __tablename__ = "ingredient_prices"
    ingredient_id: Mapped[UUID]
    supplier_id: Mapped[UUID | None]
    pack_qty: Mapped[Decimal]
    pack_price_cents: Mapped[int]
    observed_at: Mapped[datetime]
    created_at: Mapped[datetime]


class StockMovement(Entity):
    """Append-only signed change to an ingredient's stock, in its base unit."""

    __tablename__ = "stock_movements"
    ingredient_id: Mapped[UUID]
    kind: Mapped[str]
    delta: Mapped[Decimal]
    counted_qty: Mapped[Decimal | None]
    occurred_at: Mapped[datetime]
    ref_id: Mapped[UUID | None]
    note: Mapped[str | None]
    reason: Mapped[str | None]  # waste only
    photo_key: Mapped[str | None]  # waste only
    created_at: Mapped[datetime]
