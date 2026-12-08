"""initial commission statement schema

Revision ID: 20251208_0001
Revises:
Create Date: 2025-12-08
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20251208_0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PERIOD_CHECK = "period ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'"


def upgrade() -> None:
    op.create_table(
        "commission_statements",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("salesperson_id", sa.Uuid(), nullable=False),
        sa.Column("period", sa.String(length=7), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="draft"),
        sa.Column("total_cents", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("carry_in_cents", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("payable_cents", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("carry_over_cents", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("auto_confirmed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_by", sa.Uuid(), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("disputed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dispute_reason", sa.String(length=500), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by", sa.Uuid(), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_by", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "status IN ('draft', 'sent', 'confirmed', 'disputed', 'approved', 'locked')",
            name="ck_commission_statements_status_valid",
        ),
        sa.CheckConstraint(PERIOD_CHECK, name="ck_commission_statements_period_format"),
        sa.CheckConstraint(
            "payable_cents >= 0", name="ck_commission_statements_payable_non_negative"
        ),
        sa.CheckConstraint(
            "carry_over_cents <= 0", name="ck_commission_statements_carry_over_non_positive"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_commission_statements"),
    )
    op.create_index(
        "ix_commission_statements_org_id", "commission_statements", ["org_id"], unique=False
    )
    op.create_index(
        "ix_commission_statements_org_period",
        "commission_statements",
        ["org_id", "period", "status"],
        unique=False,
    )
    op.create_index(
        "uq_commission_statements_org_sales_period",
        "commission_statements",
        ["org_id", "salesperson_id", "period"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    op.create_table(
        "commission_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("salesperson_id", sa.Uuid(), nullable=False),
        sa.Column("period", sa.String(length=7), nullable=False),
        sa.Column("amount_cents", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("statement_id", sa.Uuid(), nullable=True),
        sa.Column("source_period", sa.String(length=7), nullable=True),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'effective', 'voided', 'locked')",
            name="ck_commission_records_status_valid",
        ),
        sa.CheckConstraint(PERIOD_CHECK, name="ck_commission_records_period_format"),
        sa.ForeignKeyConstraint(
            ["statement_id"], ["commission_statements.id"], name="fk_commission_records_statement", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_commission_records"),
    )
    op.create_index("ix_commission_records_org_id", "commission_records", ["org_id"], unique=False)
    op.create_index(
        "ix_commission_records_org_sales_period",
        "commission_records",
        ["org_id", "salesperson_id", "period"],
        unique=False,
    )
    op.create_index("ix_commission_records_statement", "commission_records", ["statement_id"], unique=False)

    op.create_table(
        "commission_period_locks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("period", sa.String(length=7), nullable=False),
        sa.Column("statement_id", sa.Uuid(), nullable=True),
        sa.Column("locked_by", sa.Uuid(), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(PERIOD_CHECK, name="ck_commission_period_locks_period_format"),
        sa.ForeignKeyConstraint(
            ["statement_id"], ["commission_statements.id"], name="fk_commission_period_locks_statement", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_commission_period_locks"),
        sa.UniqueConstraint("org_id", "period", name="uq_period_lock_org_period"),
    )
    op.create_index("ix_commission_period_locks_org_id", "commission_period_locks", ["org_id"], unique=False)

    op.create_table(
        "commission_statement_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("statement_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("from_status", sa.String(length=16), nullable=True),
        sa.Column("to_status", sa.String(length=16), nullable=True),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("actor_role", sa.String(length=64), nullable=True),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["statement_id"], ["commission_statements.id"], name="fk_commission_statement_events_statement", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_commission_statement_events"),
    )
    op.create_index(
        "ix_commission_statement_events_statement",
        "commission_statement_events",
        ["statement_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table("commission_statement_events")
    op.drop_table("commission_period_locks")
    op.drop_table("commission_records")
    op.drop_table("commission_statements")