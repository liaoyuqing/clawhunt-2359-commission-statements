from __future__ import annotations

from datetime import datetime
from uuid import UUID

ORG_ID = UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")

SALESPERSON_A = UUID("11111111-1111-1111-1111-111111111111")
SALESPERSON_B = UUID("22222222-2222-2222-2222-222222222222")
MANAGER = UUID("33333333-3333-3333-3333-333333333333")
FINANCE = UUID("44444444-4444-4444-4444-444444444444")

API = "/api/admin/commission"


def headers(actor: UUID, roles: list[str], org: UUID = ORG_ID) -> dict[str, str]:
    return {
        "X-Actor-Id": str(actor),
        "X-Actor-Roles": ",".join(roles),
        "X-Org-Id": str(org),
    }


MANAGER_HEADERS = headers(MANAGER, ["commission_manager"])
FINANCE_HEADERS = headers(FINANCE, ["finance"])
SALESPERSON_A_HEADERS = headers(SALESPERSON_A, ["salesperson"])
SALESPERSON_B_HEADERS = headers(SALESPERSON_B, ["salesperson"])


def create_record(
    client,
    salesperson: UUID,
    period: str,
    amount_cents: int,
    status: str = "effective",
    *,
    note: str | None = None,
    expected: int = 201,
):
    response = client.post(
        API + "/records",
        json={
            "salesperson_id": str(salesperson),
            "period": period,
            "amount_cents": amount_cents,
            "status": status,
            "note": note,
        },
        headers=MANAGER_HEADERS,
    )
    assert response.status_code == expected, response.text
    return response.json()


def generate(client, period: str, expected: int = 200):
    response = client.post(
        API + "/statements/generate", json={"period": period}, headers=MANAGER_HEADERS
    )
    assert response.status_code == expected, response.text
    return response.json()


def send(client, statement_id: str, expected: int = 200):
    response = client.post(
        API + f"/statements/{statement_id}/send", json={}, headers=MANAGER_HEADERS
    )
    assert response.status_code == expected, response.text
    return response.json()


def confirm(client, statement_id: str, who: UUID = SALESPERSON_A, expected: int = 200):
    response = client.post(
        API + f"/statements/{statement_id}/confirm",
        json={},
        headers=headers(who, ["salesperson"]),
    )
    assert response.status_code == expected, response.text
    return response.json()


def dispute(client, statement_id: str, reason: str, who: UUID = SALESPERSON_A, expected: int = 200):
    response = client.post(
        API + f"/statements/{statement_id}/dispute",
        json={"reason": reason},
        headers=headers(who, ["salesperson"]),
    )
    assert response.status_code == expected, response.text
    return response.json()


def approve(client, statement_id: str, expected: int = 200):
    response = client.post(
        API + f"/statements/{statement_id}/approve", json={}, headers=MANAGER_HEADERS
    )
    assert response.status_code == expected, response.text
    return response.json()


def lock(client, statement_id: str, expected: int = 200):
    response = client.post(
        API + f"/statements/{statement_id}/lock", json={}, headers=FINANCE_HEADERS
    )
    assert response.status_code == expected, response.text
    return response.json()


def statement_for(client, salesperson: UUID, period: str) -> dict:
    response = client.get(
        API + "/statements",
        params={"period": period, "salesperson_id": str(salesperson)},
        headers=MANAGER_HEADERS,
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["total"] == 1, payload
    return payload["items"][0]


def iso_utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
