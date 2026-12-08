"""AC2: after a period is locked, recalculation lands in the next open month."""
from __future__ import annotations

from tests.utils import (
    API,
    FINANCE_HEADERS,
    MANAGER_HEADERS,
    SALESPERSON_A,
    approve,
    confirm,
    create_record,
    generate,
    lock,
    send,
    statement_for,
)


def _lock_statement(client, statement_id: str) -> dict:
    send(client, statement_id)
    confirm(client, statement_id)
    approve(client, statement_id)
    return lock(client, statement_id)


def test_lock_freezes_records_and_redirects_recalculation(client):
    create_record(client, SALESPERSON_A, "2026-01", 100_000)
    generated = generate(client, "2026-01")
    january = generated["created"][0]
    locked = _lock_statement(client, january["id"])
    assert locked["status"] == "locked"
    assert locked["locked_at"] is not None
    assert locked["payable_cents"] == 100_000

    records = client.get(
        API + "/records", params={"period": "2026-01"}, headers=MANAGER_HEADERS
    ).json()
    assert records["total"] == 1
    assert records["items"][0]["status"] == "locked", records

    recalculated = client.post(
        API + "/records/recalculate",
        json={
            "salesperson_id": str(SALESPERSON_A),
            "period": "2026-01",
            "amount_cents": 50_000,
            "note": "corrected rate for a January deal",
        },
        headers=MANAGER_HEADERS,
    )
    assert recalculated.status_code == 200, recalculated.text
    body = recalculated.json()
    assert body["redirected"] is True
    assert body["requested_period"] == "2026-01"
    assert body["target_period"] == "2026-02"
    assert body["record"]["period"] == "2026-02"
    assert body["record"]["source_period"] == "2026-01"
    assert body["record"]["status"] == "effective"

    # The locked January statement keeps its original numbers.
    january_after = statement_for(client, SALESPERSON_A, "2026-01")
    assert january_after["status"] == "locked"
    assert january_after["total_cents"] == 100_000
    assert january_after["payable_cents"] == 100_000

    february = generate(client, "2026-02")["created"][0]
    assert february["period"] == "2026-02"
    assert february["total_cents"] == 50_000
    assert february["payable_cents"] == 50_000

    # Re-generating the locked period is refused.
    refused = client.post(
        API + "/statements/generate", json={"period": "2026-01"}, headers=MANAGER_HEADERS
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "period_locked"


def test_second_locked_period_redirects_to_following_month(client):
    create_record(client, SALESPERSON_A, "2026-02", 70_000)
    february = generate(client, "2026-02")["created"][0]
    _lock_statement(client, february["id"])

    recalculated = client.post(
        API + "/records/recalculate",
        json={
            "salesperson_id": str(SALESPERSON_A),
            "period": "2026-02",
            "amount_cents": -10_000,
            "note": "February adjustment booked after lock",
        },
        headers=FINANCE_HEADERS,
    )
    assert recalculated.status_code == 200, recalculated.text
    body = recalculated.json()
    assert body["target_period"] == "2026-03"
    assert body["record"]["period"] == "2026-03"
    assert body["record"]["amount_cents"] == -10_000


def test_lock_requires_finance_and_approved_status(client):
    create_record(client, SALESPERSON_A, "2026-01", 10_000)
    statement_id = generate(client, "2026-01")["created"][0]["id"]

    not_finance = client.post(
        API + f"/statements/{statement_id}/lock", json={}, headers=MANAGER_HEADERS
    )
    assert not_finance.status_code == 403

    send(client, statement_id)
    confirm(client, statement_id)
    # Approved is required; a confirmed statement cannot be locked.
    too_early = client.post(
        API + f"/statements/{statement_id}/lock", json={}, headers=FINANCE_HEADERS
    )
    assert too_early.status_code == 409, too_early.text
    assert too_early.json()["detail"]["code"] == "invalid_transition"
