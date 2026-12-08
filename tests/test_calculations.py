"""Pure calculation and business-day helpers."""
from __future__ import annotations

from datetime import datetime, timezone

from app.clock import add_business_days
from app.services.periods import add_months, next_unlocked_period, previous_period
from app.services.statements import compute_amounts


def test_compute_amounts_matrix():
    assert compute_amounts(100_000, 0) == (100_000, 0)
    assert compute_amounts(0, 0) == (0, 0)
    assert compute_amounts(-50_000, 0) == (0, -50_000)
    assert compute_amounts(30_000, -50_000) == (0, -20_000)
    assert compute_amounts(80_000, -50_000) == (30_000, 0)


def test_business_days():
    friday = datetime(2026, 1, 2, 10, 0, tzinfo=timezone.utc)
    assert add_business_days(friday, 5) == datetime(2026, 1, 9, 10, 0, tzinfo=timezone.utc)
    wednesday = datetime(2026, 1, 7, 9, 0, tzinfo=timezone.utc)
    assert add_business_days(wednesday, 5) == datetime(2026, 1, 14, 9, 0, tzinfo=timezone.utc)


def test_period_math():
    assert add_months("2026-01", -1) == "2025-12"
    assert add_months("2026-12", 1) == "2027-01"
    assert previous_period("2026-03") == "2026-02"
