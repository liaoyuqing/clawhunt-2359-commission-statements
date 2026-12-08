from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

PERIOD_PATTERN = r"^[0-9]{4}-(0[1-9]|1[0-2])$"
RecordStatus = Literal["pending", "effective", "voided", "locked"]


class RecordCreate(BaseModel):
    salesperson_id: UUID
    period: str = Field(pattern=PERIOD_PATTERN)
    amount_cents: int = Field(strict=True, description="Commission amount in cents; negative = adjustment")
    status: Literal["pending", "effective"] = "pending"
    note: str | None = Field(default=None, max_length=500)


class RecordOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    org_id: UUID
    salesperson_id: UUID
    period: str
    amount_cents: int
    status: str
    statement_id: UUID | None
    source_period: str | None
    note: str | None
    created_at: datetime
    locked_at: datetime | None


class RecordPage(BaseModel):
    items: list[RecordOut]
    total: int
    limit: int
    offset: int


class RecalculateRequest(BaseModel):
    salesperson_id: UUID
    period: str = Field(pattern=PERIOD_PATTERN)
    amount_cents: int = Field(strict=True, description="Corrected commission amount in cents")
    note: str | None = Field(default=None, max_length=500)


class RecalculateOut(BaseModel):
    record: RecordOut
    requested_period: str
    target_period: str
    redirected: bool
    period_locked: bool


class GenerateRequest(BaseModel):
    period: str | None = Field(default=None, pattern=PERIOD_PATTERN)


class StatementSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    org_id: UUID
    salesperson_id: UUID
    period: str
    status: str
    total_cents: int
    carry_in_cents: int
    payable_cents: int
    carry_over_cents: int
    auto_confirmed: bool
    sent_at: datetime | None
    due_at: datetime | None
    confirmed_at: datetime | None
    approved_at: datetime | None
    locked_at: datetime | None


class StatementEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    action: str
    from_status: str | None
    to_status: str | None
    actor_id: UUID | None
    actor_role: str | None
    note: str | None
    created_at: datetime


class StatementDetail(StatementSummary):
    disputed_at: datetime | None
    dispute_reason: str | None
    sent_by: UUID | None
    approved_by: UUID | None
    locked_by: UUID | None
    records: list[RecordOut] = []
    events: list[StatementEventOut] = []


class StatementPage(BaseModel):
    items: list[StatementSummary]
    total: int
    limit: int
    offset: int


class GenerateOut(BaseModel):
    period: str
    created: list[StatementSummary]
    skipped_salesperson_ids: list[UUID]


class TransitionNote(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class DisputeRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class SweepOut(BaseModel):
    auto_confirmed: int
    statement_ids: list[UUID]