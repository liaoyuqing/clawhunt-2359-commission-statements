from __future__ import annotations

from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import DomainError
from app.models import CommissionPeriodLock


def parse_period(period: str) -> tuple[int, int]:
    try:
        year_raw, month_raw = period.split("-")
        year, month = int(year_raw), int(month_raw)
    except (ValueError, AttributeError) as exc:
        raise ValueError("period must look like YYYY-MM") from exc
    if not 1 <= month <= 12:
        raise ValueError("period month must be 01..12")
    return year, month


def format_period(year: int, month: int) -> str:
    return f"{year:04d}-{month:02d}"


def add_months(period: str, delta: int) -> str:
    year, month = parse_period(period)
    index = year * 12 + (month - 1) + delta
    return format_period(index // 12, index % 12 + 1)


def previous_period(period: str) -> str:
    return add_months(period, -1)


def current_period(now: datetime, tz_name: str = "Asia/Shanghai") -> str:
    local = now.astimezone(ZoneInfo(tz_name))
    return format_period(local.year, local.month)


def previous_month_period(now: datetime, tz_name: str = "Asia/Shanghai") -> str:
    return previous_period(current_period(now, tz_name))


def is_period_locked(session: Session, org_id: UUID, period: str) -> bool:
    stmt = select(CommissionPeriodLock.id).where(
        CommissionPeriodLock.org_id == org_id,
        CommissionPeriodLock.period == period,
        CommissionPeriodLock.deleted_at.is_(None),
    )
    return session.execute(stmt).first() is not None


def next_unlocked_period(session: Session, org_id: UUID, start_period: str) -> str:
    candidate = start_period
    for _ in range(240):
        if not is_period_locked(session, org_id, candidate):
            return candidate
        candidate = add_months(candidate, 1)
    raise DomainError(409, "no_open_period", "no unlocked period found within 20 years")
