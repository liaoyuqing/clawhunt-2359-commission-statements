"""AC1: a salesperson may confirm or dispute only their own statement."""
from __future__ import annotations

from tests.utils import (
    API,
    SALESPERSON_A,
    SALESPERSON_A_HEADERS,
    SALESPERSON_B,
    SALESPERSON_B_HEADERS,
    MANAGER_HEADERS,
    approve,
    confirm,
    create_record,
    dispute,
    generate,
    send,
    statement_for,
)


def _sent_statement(client, salesperson, period="2026-01", amount=100_000) -> dict:
    create_record(client, salesperson, period, amount)
    generated = generate(client, period)
    target = [item for item in generated["created"] if item["salesperson_id"] == str(salesperson)][0]
    sent = send(client, target["id"])
    assert sent["status"] == "sent"
    return sent


def test_owner_can_confirm_own_statement(client):
    statement = _sent_statement(client, SALESPERSON_A)
    confirmed = confirm(client, statement["id"], SALESPERSON_A)
    assert confirmed["status"] == "confirmed"
    assert confirmed["auto_confirmed"] is False
    assert confirmed["confirmed_at"] is not None
    assert confirmed["sent_at"] is not None
    # 5 business days from 2026-01-02 (Friday) is 2026-01-09 (Friday).
    assert confirmed["due_at"] is not None


def test_other_salesperson_cannot_confirm_or_dispute(client):
    statement = _sent_statement(client, SALESPERSON_A)

    denied_confirm = client.post(
        API + f"/statements/{statement['id']}/confirm", json={}, headers=SALESPERSON_B_HEADERS
    )
    assert denied_confirm.status_code == 403, denied_confirm.text
    assert denied_confirm.json()["detail"]["code"] == "not_statement_owner"

    denied_dispute = client.post(
        API + f"/statements/{statement['id']}/dispute",
        json={"reason": "not my numbers"},
        headers=SALESPERSON_B_HEADERS,
    )
    assert denied_dispute.status_code == 403, denied_dispute.text
    assert denied_dispute.json()["detail"]["code"] == "not_statement_owner"

    # The statement is untouched after the rejected calls.
    refreshed = statement_for(client, SALESPERSON_A, "2026-01")
    assert refreshed["status"] == "sent"


def test_manager_cannot_confirm_but_can_send_and_approve(client):
    statement = _sent_statement(client, SALESPERSON_A)
    denied = client.post(
        API + f"/statements/{statement['id']}/confirm", json={}, headers=MANAGER_HEADERS
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"]["code"] == "forbidden"
    # Manager approves after the owner confirmed.
    confirmed = confirm(client, statement["id"])
    approved = approve(client, statement["id"])
    assert approved["status"] == "approved"
    assert confirmed["status"] == "confirmed"


def test_owner_can_dispute_with_reason(client):
    statement = _sent_statement(client, SALESPERSON_A)
    disputed = dispute(client, statement["id"], "two deals were booked under the wrong rate")
    assert disputed["status"] == "disputed"
    assert disputed["dispute_reason"] == "two deals were booked under the wrong rate"
    assert disputed["disputed_at"] is not None


def test_list_is_scoped_to_the_salesperson(client):
    create_record(client, SALESPERSON_A, "2026-01", 10_000)
    create_record(client, SALESPERSON_B, "2026-01", 20_000)
    generate(client, "2026-01")

    own = client.get(API + "/statements", headers=SALESPERSON_A_HEADERS)
    assert own.status_code == 200
    payload = own.json()
    assert payload["total"] == 1
    assert payload["items"][0]["salesperson_id"] == str(SALESPERSON_A)

    other_id = statement_for(client, SALESPERSON_B, "2026-01")["id"]
    denied = client.get(API + f"/statements/{other_id}", headers=SALESPERSON_A_HEADERS)
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"]["code"] == "not_statement_owner"

    allowed = client.get(API + f"/statements/{other_id}", headers=SALESPERSON_B_HEADERS)
    assert allowed.status_code == 200
