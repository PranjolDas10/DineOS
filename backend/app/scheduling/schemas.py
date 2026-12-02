from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Role = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
MAX_SHIFT = timedelta(hours=16)  # same limit as the DB CHECK; here for a readable error


class StaffCreate(BaseModel):
    id: UUID | None = None
    name: Name
    hourly_rate_cents: Annotated[int, Field(ge=0)]
    # The team member (user id) who signs in as this person; links "my shifts" to an account.
    user_id: UUID | None = None


class StaffUpdate(BaseModel):
    name: Name | None = None
    hourly_rate_cents: Annotated[int, Field(ge=0)] | None = None
    active: bool | None = None
    user_id: UUID | None = None  # null unlinks


class StaffOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    hourly_rate_cents: int
    active: bool
    user_id: UUID | None
    version: int
    created_at: datetime
    updated_at: datetime


class ShiftTimes(BaseModel):
    starts_at: AwareDatetime
    ends_at: AwareDatetime

    @model_validator(mode="after")
    def sane_length(self) -> Self:
        if not timedelta(0) < self.ends_at - self.starts_at <= MAX_SHIFT:
            raise ValueError("a shift must end after it starts and last at most 16 hours")
        return self


class ShiftCreate(ShiftTimes):
    id: UUID | None = None
    staff_id: UUID
    note: Note | None = None
    role: Role | None = None


class ShiftUpdate(ShiftTimes):
    """Moving a shift. To give it to someone else, delete it and create a new one
    (the new person's rate must be snapshotted). role is left alone unless it is sent
    (null clears it); note is always replaced."""

    note: Note | None = None
    role: Role | None = None


class ShiftOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    staff_id: UUID
    starts_at: datetime
    ends_at: datetime
    hourly_rate_cents: int
    note: str | None
    role: str | None
    version: int


class ShiftList(BaseModel):
    items: list[ShiftOut]


class MyShiftOut(BaseModel):
    """A shift as the person working it sees it: no pay rate (money is managers' only)."""

    model_config = ConfigDict(from_attributes=True)
    id: UUID
    staff_id: UUID
    starts_at: datetime
    ends_at: datetime
    note: str | None
    role: str | None


class MyShiftList(BaseModel):
    items: list[MyShiftOut]


class LaborDay(BaseModel):
    date: date
    hours: Decimal
    labor_cents: int


class LaborReport(BaseModel):
    timezone: str
    days: list[LaborDay]
    total_hours: Decimal
    total_labor_cents: int
