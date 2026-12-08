"""State machine, permissions, validation and org isolation."""
from __future__ import annotations

from uuid import uuid4

from tests.utils import (
    API,
    FINANCE_HEADERS,
    MANAGER_HEADERS,
    ORG_ID,
    SALESPERSON_A,
    SALESPERSON_A_HEADERS,
    approve,
    confirm,
    create_record,
    dispute,
    generate,
    headers,
    lock,
    send,
)


def _draft(client, period: str = "2026-01") -> str:
    create_record(client, SALESPERSON_A, period, 10_000)
    return generate(client, period)["created"][0]["id"]


def test_full_happy_path_records_every_event(client):
    statement_id = _draft(client)
    send(client, statement_id)
    confirm(client, statement_id)
    approve(client, statement_id)
    locked = lock(client, statement_id)
    assert locked["status"] == "locked"

    detail = client.get(API + f"/statements/{statement_id}", headers=MANAGER_HEADERS).json()
    assert [event["action"] for event in detail["events"]] == [
        "generated",
        "sent",
        "confirmed",
        "approved",
        "locked",
    ]
    assert len(detail["records"]) == 1
    assert detail["records"][0]["statement_id"] == statement_id


def test_invalid_transitions_are_rejected(client):
    statement_id = _draft(client)
    # Confirming a draft is not allowed.
    early = confirm(client, statement_id, expected=409)
    assert early["detail"]["code"] == "invalid_transition"

    send(client, statement_id)
    # Approving before confirmation is not allowed.
    early_approve = approve(client, statement_id, expected=409)
    assert early_approve["detail"]["code"] == "invalid_transition"
    # Sending twice is not allowed.
    again = client.post(
        API + f"/statements/{statement_id}/send", json={}, headers=MANAGER_HEADERS
    )
    assert again.status_code == 409

    confirm(client, statement_id)
    approve(client, statement_id)
    lock(client, statement_id)
    reapprove = approve(client, statement_id, expected=409)
    assert reapprove["detail"]["code"] == "statement_locked"


def test_dispute_validation(client):
    statement_id = _draft(client)
    send(client, statement_id)

    empty = client.post(
        API + f"/statements/{statement_id}/dispute",
        json={"reason": "   "},
        headers=SALESPERSON_A_HEADERS,
    )
    assert empty.status_code == 422, empty.text

    too_long = client.post(
        API + f"/statements/{statement_id}/dispute",
        json={"reason": "x" * 501},
        headers=SALESPERSON_A_HEADERS,
    )
    assert too_long.status_code == 422, too_long.text

    ok = dispute(client, statement_id, "amount 1000 should be 1200")
    assert ok["status"] == "disputed"
    # A disputed statement cannot be confirmed directly.
    after = confirm(client, statement_id, expected=409)
    assert after["detail"]["code"] == "invalid_transition"


def test_unauthenticated_and_unknown_roles(client):
    anonymous = client.get(API + "/statements")
    assert anonymous.status_code == 401
    assert anonymous.json()["detail"]["code"] == "unauthenticated"

    intern = client.get(
        API + "/statements", headers=headers(uuid4(), ["intern"])
    )
    assert intern.status_code == 200  # read is allowed for any authenticated role

    denied = client.post(
        API + "/statements/generate",
        json={"period": "2026-01"},
        headers=headers(uuid4(), ["intern"]),
    )
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "forbidden"


def test_generate_is_idempotent(client):
    create_record(client, SALESPERSON_A, "2026-01", 25_000)
    first = generate(client, "2026-01")
    assert len(first["created"]) == 1
    second = generate(client, "2026-01")
    assert second["created"] == []
    assert second["skipped_salesperson_ids"] == [str(SALESPERSON_A)]


def test_invalid_period_and_amount_validation(client):
    bad_period = client.post(
        API + "/records",
        json={
            "salesperson_id": str(SALESPERSON_A),
            "period": "2026-13",
            "amount_cents": 100,
        },
        headers=MANAGER_HEADERS,
    )
    assert bad_period.status_code == 422

    bad_amount = client.post(
        API + "/records",
        json={
            "salesperson_id": str(SALESPERSON_A),
            "period": "2026-01",
            "amount_cents": "1000",
        },
        headers=MANAGER_HEADERS,
    )
    assert bad_amount.status_code == 422


def test_unknown_statement_returns_404(client):
    response = client.get(API + f"/statements/{uuid4()}", headers=MANAGER_HEADERS)
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "statement_not_found"


def test_other_org_cannot_see_statement(client):
    statement_id = _draft(client)
    other_org_manager = headers(
        uuid4(), ["commission_manager"], org=uuid4()
    )
    response = client.get(API + f"/statements/{statement_id}", headers=other_org_manager)
    assert response.status_code == 404

    listing = client.get(API + "/statements", headers=other_org_manager).json()
    assert listing["total"] == 0


def test_finance_can_create_records_but_not_send(client):
    created = client.post(
        API + "/records",
        json={
            "salesperson_id": str(SALESPERSON_A),
            "period": "2026-02",
            "amount_cents": -5_000,
            "status": "effective",
        },
        headers=FINANCE_HEADERS,
    )
    assert created.status_code == 201, created.text
    statement_id = generate(client, "2026-02")["created"][0]["id"]
    denied = client.post(
        API + f"/statements/{statement_id}/send", json={}, headers=FINANCE_HEADERS
    )
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "forbidden"
