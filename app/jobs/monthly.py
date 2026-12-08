"""Monthly statement generation and auto-confirm sweep.

Both functions are import-safe with no side effects and are used by
APScheduler, by the ops CLI (python -m app.jobs.monthly) and by tests.
"""
from __future__ import annotations

import argparse
from datetime import datetime
from uuid import UUID

from sqlalchemy import distinct, select

from app.clock import utcnow
from app.config import get_settings
from app.db import SessionLocal
from app.iam import ROLE_COMMISSION_MANAGER, Principal
from app.models import (
    RECORD_EFFECTIVE,
    RECORD_LOCKED,
    STATUS_SENT,
    CommissionRecord,
    CommissionStatement,
)
from app.services.periods import previous_month_period
from app.services.statements import auto_confirm_due, generate_for_period

SYSTEM_ACTOR_ID = UUID("00000000-0000-0000-0000-0000000000ff")


def _system_principal(org_id: UUID) -> Principal:
    return Principal(
        actor_id=SYSTEM_ACTOR_ID,
        org_id=org_id,
        roles=frozenset({ROLE_COMMISSION_MANAGER}),
    )


def generate_period(period: str, now: datetime | None = None) -> list[UUID]:
    """Generate statements for every org that has commission records in *period*."""
    now = now or utcnow()
    created: list[UUID] = []
    with SessionLocal() as session:
        org_ids = (
            session.execute(
                select(distinct(CommissionRecord.org_id)).where(
                    CommissionRecord.period == period,
                    CommissionRecord.deleted_at.is_(None),
                    CommissionRecord.status.in_([RECORD_EFFECTIVE, RECORD_LOCKED]),
                )
            )
            .scalars()
            .all()
        )
        for org_id in org_ids:
            _, statements, _ = generate_for_period(
                session, org_id=org_id, period=period, actor=_system_principal(org_id), now=now
            )
            created.extend(item.id for item in statements)
    return created


def generate_previous_month(now: datetime | None = None) -> list[UUID]:
    now = now or utcnow()
    settings = get_settings()
    period = previous_month_period(now, settings.scheduler_timezone)
    return generate_period(period, now=now)


def sweep_auto_confirm(now: datetime | None = None) -> list[UUID]:
    now = now or utcnow()
    confirmed: list[UUID] = []
    with SessionLocal() as session:
        org_ids = (
            session.execute(
                select(distinct(CommissionStatement.org_id)).where(
                    CommissionStatement.status == STATUS_SENT,
                    CommissionStatement.deleted_at.is_(None),
                )
            )
            .scalars()
            .all()
        )
        for org_id in org_ids:
            confirmed.extend(auto_confirm_due(session, org_id, now))
    return confirmed


def main() -> None:
    parser = argparse.ArgumentParser(description="Commission statement jobs")
    parser.add_argument("--period", help="YYYY-MM; defaults to previous month")
    parser.add_argument(
        "--sweep", action="store_true", help="only run the auto-confirm sweep"
    )
    args = parser.parse_args()
    if args.sweep:
        ids = sweep_auto_confirm()
        print("auto_confirmed=" + str(len(ids)))
        return
    if args.period:
        ids = generate_period(args.period)
    else:
        ids = generate_previous_month()
    print("generated=" + str(len(ids)))


if __name__ == "__main__":
    main()
