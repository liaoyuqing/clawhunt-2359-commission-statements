from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from app.clock import utcnow

RECORD_PENDING = "pending"
RECORD_EFFECTIVE = "effective"
RECORD_VOIDED = "voided"
RECORD_LOCKED = "locked"
RECORD_STATUSES = (RECORD_PENDING, RECORD_EFFECTIVE, RECORD_VOIDED, RECORD_LOCKED)

STATUS_DRAFT = "draft"
STATUS_SENT = "sent"
STATUS_CONFIRMED = "confirmed"
STATUS_DISPUTED = "disputed"
STATUS_APPROVED = "approved"
STATUS_LOCKED = "locked"
STATEMENT_STATUSES = (
    STATUS_DRAFT,
    STATUS_SENT,
    STATUS_CONFIRMED,
    STATUS_DISPUTED,
    STATUS_APPROVED,
    STATUS_LOCKED,
)

PERIOD_PATTERN = r"^[0-9]{4}-(0[1-9]|1[0-2])$"

metadata = MetaData(
    naming_convention={
        "ix": "ix_%(column_0_label)s",
        "uq": "uq_%(table_name)s_%(column_0_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_name)s",
        "pk": "pk_%(table_name)s",
    }
)


class Base(DeclarativeBase):
    metadata = metadata


class OrgScopedMixin:
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    site_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CommissionRecord(OrgScopedMixin, Base):
    """One commission entry, amounts are integer cents (negative = adjustment)."""

    __tablename__ = "commission_records"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'effective', 'voided', 'locked')",
            name="status_valid",
        ),
        CheckConstraint("period ~ '" + PERIOD_PATTERN + "'", name="period_format"),
        Index("ix_commission_records_org_sales_period", "org_id", "salesperson_id", "period"),
        Index("ix_commission_records_statement", "statement_id"),
    )

    salesperson_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    period: Mapped[str] = mapped_column(String(7), nullable=False)
    amount_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=RECORD_PENDING)
    statement_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("commission_statements.id", ondelete="SET NULL", name="fk_commission_records_statement"),
        nullable=True,
    )
    source_period: Mapped[str | None] = mapped_column(String(7), nullable=True)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    statement: Mapped["CommissionStatement | None"] = relationship(back_populates="records")


class CommissionStatement(OrgScopedMixin, Base):
    """Monthly statement for one salesperson and one period."""

    __tablename__ = "commission_statements"
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'sent', 'confirmed', 'disputed', 'approved', 'locked')",
            name="status_valid",
        ),
        CheckConstraint("period ~ '" + PERIOD_PATTERN + "'", name="period_format"),
        CheckConstraint("payable_cents >= 0", name="payable_non_negative"),
        CheckConstraint("carry_over_cents <= 0", name="carry_over_non_positive"),
        Index(
            "uq_commission_statements_org_sales_period",
            "org_id",
            "salesperson_id",
            "period",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("ix_commission_statements_org_period", "org_id", "period", "status"),
    )

    salesperson_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    period: Mapped[str] = mapped_column(String(7), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=STATUS_DRAFT)
    total_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    carry_in_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    payable_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    carry_over_cents: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    auto_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    disputed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dispute_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    locked_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)

    records: Mapped[list[CommissionRecord]] = relationship(
        back_populates="statement", order_by="CommissionRecord.created_at"
    )


class CommissionPeriodLock(OrgScopedMixin, Base):
    """A period is locked for the whole org once finance locks a statement."""

    __tablename__ = "commission_period_locks"
    __table_args__ = (
        CheckConstraint("period ~ '" + PERIOD_PATTERN + "'", name="period_format"),
        UniqueConstraint("org_id", "period", name="uq_period_lock_org_period"),
    )

    period: Mapped[str] = mapped_column(String(7), nullable=False)
    statement_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("commission_statements.id", ondelete="SET NULL", name="fk_commission_period_locks_statement"),
        nullable=True,
    )
    locked_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    locked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class CommissionStatementEvent(Base):
    """Append-only audit trail for statement state transitions."""

    __tablename__ = "commission_statement_events"
    __table_args__ = (Index("ix_commission_statement_events_statement", "statement_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    statement_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("commission_statements.id", ondelete="CASCADE", name="fk_commission_statement_events_statement"),
        nullable=False,
    )
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    to_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    actor_role: Mapped[str | None] = mapped_column(String(64), nullable=True)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    payload: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), default=utcnow
    )