from __future__ import annotations

from datetime import date, datetime, timedelta, timezone


def utcnow() -> datetime:
    """Single clock entry point so tests can freeze time."""
    return datetime.now(timezone.utc)


def add_business_days(start: datetime, days: int) -> datetime:
    """Return start advanced by *days* working days (Mon-Fri).

    The time-of-day is preserved. Saturdays and Sundays are skipped; for
    deployments that observe public holidays the caller can wrap this helper
    with a holiday calendar without changing the API contract.
    """
    if days < 0:
        raise ValueError("days must be >= 0")
    current = start
    remaining = days
    while remaining > 0:
        current = current + timedelta(days=1)
        if current.weekday() < 5:
            remaining -= 1
    return current


def business_days_between(start: date, end: date) -> int:
    """Count weekdays in (start, end]; used by checks and reports."""
    if end <= start:
        return 0
    total = 0
    cursor = start
    while cursor < end:
        cursor = cursor + timedelta(days=1)
        if cursor.weekday() < 5:
            total += 1
    return total
