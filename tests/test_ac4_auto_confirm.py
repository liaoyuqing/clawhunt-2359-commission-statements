"""AC4: a sent statement auto-confirms after 5 working days (frozen clock)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from freezegun import freeze_time

from tests.utils import (
    API,
    MANAGER_HEADERS,
    SALESPERSON_A,
    create_record,
    generate,
    iso_utc,
    send,
)

FRIDAY_SEND = datetime(2026, 1, 2, 10, 0, tzinfo=timezone.utc)
FIVE_WORKING_DAYS_LATER = datetime(2026, 1, 9, 10, 0, tzinfo=timezone.utc)


def _sent(client, send_at: datetime = FRIDAY_SEND) -> dict:
    create_record(client, SALESPERSON_A, "2026-01", 120_000)
    statement_id = generate(client, "2026-01")["created"][0]["id"]
    with freeze_time(send_at):
        sent = send(client, statement_id)
    return sent


def _sweep(client) -> dict:
    response = client.post(
        API + "/statements/auto-confirm-sweep", json={}, headers=MANAGER_HEADERS
    )
    assert response.status_code == 200, response.text
    return response.json()


def _detail(client, statement_id: str) -> dict:
    response = client.get(API + f"/statements/{statement_id}", headers=MANAGER_HEADERS)
    assert response.status_code == 200, response.text
    return response.json()


def test_due_at_is_five_business_days_after_send(client):
    sent = _sent(client)
    assert iso_utc(sent["due_at"]) == FIVE_WORKING_DAYS_LATER


def test_weekend_is_skipped_in_the_deadline(client):
    wednesday = datetime(2026, 1, 7, 9, 0, tzinfo=timezone.utc)
    sent = _sent(client, wednesday)
    # Thu 8, Fri 9, Mon 12, Tue 13, Wed 14.
    assert iso_utc(sent["due_at"]) == datetime(2026, 1, 14, 9, 0, tzinfo=timezone.utc)


def test_sweep_does_not_confirm_before_deadline(client):
    sent = _sent(client)
    with freeze_time(FIVE_WORKING_DAYS_LATER - timedelta(seconds=1)):
        result = _sweep(client)
    assert result["auto_confirmed"] == 0
    assert _detail(client, sent["id"])["status"] == "sent"


def test_sweep_auto_confirms_at_deadline(client):
    sent = _sent(client)
    with freeze_time(FIVE_WORKING_DAYS_LATER):
        result = _sweep(client)
    assert result["auto_confirmed"] == 1
    assert result["statement_ids"] == [sent["id"]]

    detail = _detail(client, sent["id"])
    assert detail["status"] == "confirmed"
    assert detail["auto_confirmed"] is True
    assert iso_utc(detail["confirmed_at"]) == FIVE_WORKING_DAYS_LATER
    actions = [event["action"] for event in detail["events"]]
    assert "auto_confirmed" in actions

    # A second sweep is idempotent.
    with freeze_time(FIVE_WORKING_DAYS_LATER + timedelta(days=1)):
        again = _sweep(client)
    assert again["auto_confirmed"] == 0


def test_manual_confirm_before_deadline_is_not_flagged_auto(client):
    from tests.utils import confirm

    sent = _sent(client)
    with freeze_time(FRIDAY_SEND + timedelta(days=3)):
        confirmed = confirm(client, sent["id"])
    assert confirmed["status"] == "confirmed"
    assert confirmed["auto_confirmed"] is False
