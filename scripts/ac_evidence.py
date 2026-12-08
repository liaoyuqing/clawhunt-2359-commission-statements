"""Live acceptance-criteria evidence against a real PostgreSQL database.

Run:  python scripts/ac_evidence.py
The script truncates the four commission tables, drives the HTTP API through
FastAPI TestClient (same ASGI app served by uvicorn) and prints the measured
values that the delivery note quotes. Exit code 0 means every assertion held.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from freezegun import freeze_time
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db import engine
from app.main import app

ORG = UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
A = UUID("11111111-1111-1111-1111-111111111111")
B = UUID("22222222-2222-2222-2222-222222222222")
MGR = UUID("33333333-3333-3333-3333-333333333333")
FIN = UUID("44444444-4444-4444-4444-444444444444")
API = "/api/admin/commission"


def hd(actor: UUID, roles: str, org: UUID = ORG) -> dict[str, str]:
    return {"X-Actor-Id": str(actor), "X-Actor-Roles": roles, "X-Org-Id": str(org)}


M = hd(MGR, "commission_manager")
F = hd(FIN, "finance")
HA = hd(A, "salesperson")
HB = hd(B, "salesperson")


def check(label: str, actual, expected) -> None:
    ok = actual == expected
    print(("PASS " if ok else "FAIL ") + label + " | expected=" + repr(expected) + " actual=" + repr(actual))
    if not ok:
        sys.exit(1)


def instant(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def truncate() -> None:
    with engine.begin() as conn:
        conn.execute(text(
            "TRUNCATE commission_statement_events, commission_period_locks, "
            "commission_records, commission_statements RESTART IDENTITY CASCADE"
        ))


def record(client, who: UUID, period: str, amount: int, status: str = "effective") -> dict:
    resp = client.post(
        API + "/records",
        json={"salesperson_id": str(who), "period": period, "amount_cents": amount, "status": status},
        headers=M,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def generate(client, period: str) -> dict:
    resp = client.post(API + "/statements/generate", json={"period": period}, headers=M)
    assert resp.status_code == 200, resp.text
    return resp.json()


def statement(client, salesperson: UUID, period: str) -> dict:
    resp = client.get(
        API + "/statements", params={"period": period, "salesperson_id": str(salesperson)}, headers=M
    )
    assert resp.status_code == 200, resp.text
    rows = resp.json()["items"]
    assert len(rows) == 1, rows
    return rows[0]


def main() -> None:
    truncate()
    client = TestClient(app)

    print("== AC1: only the owning salesperson may confirm/dispute ==")
    record(client, A, "2026-01", 120000)
    generate(client, "2026-01")
    st = statement(client, A, "2026-01")
    sid = st["id"]
    check("send as manager -> 200 sent", client.post(API + f"/statements/{sid}/send", json={}, headers=M).status_code, 200)
    r_other = client.post(API + f"/statements/{sid}/confirm", json={}, headers=HB)
    check("salesperson B confirm A statement -> 403", r_other.status_code, 403)
    check("error code is not_statement_owner", r_other.json()["detail"]["code"], "not_statement_owner")
    r_other_d = client.post(API + f"/statements/{sid}/dispute", json={"reason": "wrong amount"}, headers=HB)
    check("salesperson B dispute A statement -> 403", r_other_d.status_code, 403)
    check("manager confirm -> 403 (role guard)", client.post(API + f"/statements/{sid}/confirm", json={}, headers=M).status_code, 403)
    r_own = client.post(API + f"/statements/{sid}/confirm", json={}, headers=HA)
    check("owner A confirm -> 200", r_own.status_code, 200)
    check("status after owner confirm", r_own.json()["status"], "confirmed")
    check("confirmed_at is set", r_own.json()["confirmed_at"] is not None, True)

    print("== AC2: lock freezes the period; later recalculation lands in next month ==")
    record(client, A, "2026-02", 80000)
    record(client, A, "2026-02", 20000, status="pending")
    generate(client, "2026-02")
    check("pending record excluded from total", statement(client, A, "2026-02")["total_cents"], 80000)
    sid2 = statement(client, A, "2026-02")["id"]
    client.post(API + f"/statements/{sid2}/send", json={}, headers=M)
    client.post(API + f"/statements/{sid2}/confirm", json={}, headers=HA)
    client.post(API + f"/statements/{sid2}/approve", json={}, headers=M)
    r_lock = client.post(API + f"/statements/{sid2}/lock", json={}, headers=F)
    check("finance lock -> 200", r_lock.status_code, 200)
    check("statement status after lock", r_lock.json()["status"], "locked")
    check("every 2026-02 record now locked",
          [x["status"] for x in client.get(API + "/records", params={"period": "2026-02"}, headers=M).json()["items"]].count("locked"), 2)
    r_gen = client.post(API + "/statements/generate", json={"period": "2026-02"}, headers=M)
    check("regenerating a locked period -> 409", r_gen.status_code, 409)
    check("409 code is period_locked", r_gen.json()["detail"]["code"], "period_locked")
    r_rec = client.post(API + "/records/recalculate",
                        json={"salesperson_id": str(A), "period": "2026-02", "amount_cents": 12345}, headers=M)
    check("recalculate locked period -> 200", r_rec.status_code, 200)
    body = r_rec.json()
    check("requested_period stays 2026-02", body["requested_period"], "2026-02")
    check("target_period redirected to 2026-03", body["target_period"], "2026-03")
    check("redirected flag", body["redirected"], True)
    check("new record period is 2026-03", body["record"]["period"], "2026-03")
    check("new record remembers source_period", body["record"]["source_period"], "2026-02")
    check("2026-02 record count unchanged", client.get(API + "/records", params={"period": "2026-02"}, headers=M).json()["total"], 2)

    print("== AC3: negative totals produce payable 0 and carry into next month ==")
    record(client, B, "2026-04", -30000)
    generate(client, "2026-04")
    s4 = statement(client, B, "2026-04")
    check("2026-04 total_cents", s4["total_cents"], -30000)
    check("2026-04 payable_cents", s4["payable_cents"], 0)
    check("2026-04 carry_over_cents", s4["carry_over_cents"], -30000)
    record(client, B, "2026-05", 10000)
    generate(client, "2026-05")
    s5 = statement(client, B, "2026-05")
    check("2026-05 carry_in_cents", s5["carry_in_cents"], -30000)
    check("2026-05 total_cents", s5["total_cents"], 10000)
    check("2026-05 payable_cents (net -20000)", s5["payable_cents"], 0)
    check("2026-05 carry_over_cents (still negative)", s5["carry_over_cents"], -20000)

    print("== AC4: five business days then auto_confirmed (frozen clock) ==")
    with freeze_time("2026-01-02 10:00:00"):
        record(client, A, "2026-06", 50000)
        generate(client, "2026-06")
        sid4 = statement(client, A, "2026-06")["id"]
        sent = client.post(API + f"/statements/{sid4}/send", json={}, headers=M).json()
        check("due_at = Fri 2026-01-02 + 5 business days (UTC)", instant(sent["due_at"]), datetime(2026, 1, 9, 10, 0, tzinfo=timezone.utc))
    with freeze_time("2026-01-09 09:59:59"):
        sweep = client.post(API + "/statements/auto-confirm-sweep", json={}, headers=F).json()
        check("sweep one second before due -> 0", sweep["auto_confirmed"], 0)
    with freeze_time("2026-01-09 10:00:00"):
        sweep = client.post(API + "/statements/auto-confirm-sweep", json={}, headers=F).json()
        check("sweep at due -> 1", sweep["auto_confirmed"], 1)
        detail = client.get(API + f"/statements/{sid4}", headers=HA).json()
        check("auto_confirmed flag true", detail["auto_confirmed"], True)
        check("status confirmed", detail["status"], "confirmed")
        check("confirmed_at = deadline (UTC)", instant(detail["confirmed_at"]), datetime(2026, 1, 9, 10, 0, tzinfo=timezone.utc))
    print("ALL AC CHECKS PASSED")


if __name__ == "__main__":
    main()