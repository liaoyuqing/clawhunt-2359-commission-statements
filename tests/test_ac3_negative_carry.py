"""AC3: negative totals produce payable 0 and carry the deficit to next month."""
from __future__ import annotations

from tests.utils import (
    API,
    MANAGER_HEADERS,
    SALESPERSON_A,
    create_record,
    generate,
    statement_for,
)


def _void(client, record_id: str) -> dict:
    response = client.post(API + f"/records/{record_id}/void", json={}, headers=MANAGER_HEADERS)
    assert response.status_code == 200, response.text
    return response.json()


def test_negative_total_is_carried_over(client):
    create_record(client, SALESPERSON_A, "2026-01", -50_000)
    voided = create_record(client, SALESPERSON_A, "2026-01", 99_900)
    _void(client, voided["id"])
    create_record(client, SALESPERSON_A, "2026-01", 77_700, status="pending")

    january = generate(client, "2026-01")["created"][0]
    assert january["total_cents"] == -50_000
    assert january["carry_in_cents"] == 0
    assert january["payable_cents"] == 0
    assert january["carry_over_cents"] == -50_000

    detail = client.get(
        API + f"/statements/{january['id']}", headers=MANAGER_HEADERS
    ).json()
    assert len(detail["records"]) == 1
    assert detail["records"][0]["amount_cents"] == -50_000

    create_record(client, SALESPERSON_A, "2026-02", 30_000)
    february = generate(client, "2026-02")["created"][0]
    assert february["carry_in_cents"] == -50_000
    assert february["total_cents"] == 30_000
    assert february["payable_cents"] == 0
    assert february["carry_over_cents"] == -20_000

    create_record(client, SALESPERSON_A, "2026-03", 100_000)
    march = generate(client, "2026-03")["created"][0]
    assert march["carry_in_cents"] == -20_000
    assert march["payable_cents"] == 80_000
    assert march["carry_over_cents"] == 0


def test_positive_total_with_prior_carry_is_capped_correctly(client):
    create_record(client, SALESPERSON_A, "2026-04", -100_000)
    april = generate(client, "2026-04")["created"][0]
    assert april["payable_cents"] == 0
    assert april["carry_over_cents"] == -100_000

    create_record(client, SALESPERSON_A, "2026-05", 150_000)
    may = generate(client, "2026-05")["created"][0]
    assert may["carry_in_cents"] == -100_000
    assert may["payable_cents"] == 50_000
    assert may["carry_over_cents"] == 0

    june = generate(client, "2026-06", expected=200)
    assert june["created"] == []

    # The last statement is still queryable and its carry is zero.
    last = statement_for(client, SALESPERSON_A, "2026-05")
    assert last["carry_over_cents"] == 0
