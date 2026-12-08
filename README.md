# Commission Statements Service (order 2359, S6-COMM-015)

Monthly commission statements for a member-space platform: generate one draft
statement per salesperson on the 3rd of each month, let the salesperson confirm
or dispute it, let the commission manager approve it and let finance lock the
period. The service only records payable commission; it never initiates a
payment.

Stack: Python 3.11, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 16. All amounts
are integer cents. No third-party SDK sends data outside the deployment.

## Layout

```
app/
  main.py                 FastAPI app, error mapping, health check
  config.py               environment settings
  db.py                   engine and request-scoped sessions
  iam.py                  S2-IAM integration stub (header based)
  models.py               SQLAlchemy models
  schemas.py              request/response models
  clock.py                UTC clock and working-day math
  services/
    periods.py            period math, period locks
    statements.py         generation, state machine, carry-over, auto-confirm
  routers/
    statements.py         /api/admin/commission/statements
    records.py            /api/admin/commission/records
  jobs/monthly.py         scheduled generation and auto-confirm sweep
  scheduler.py            APScheduler cron wiring
alembic/                  migration environment and initial revision
tests/                    pytest suite (PostgreSQL 16 required)
scripts/                  ac_evidence.py and smoke.ps1 (runnable evidence)
docs/                     captured test output and AC evidence logs
```

## Data model

Every business table carries id UUID, org_id, site_id, created_at, created_by,
updated_at and deleted_at (soft delete).

- commission_records: one entry per deal/adjustment. amount_cents is a signed
  integer (negative = deduction). status is pending, effective, voided or
  locked. Only effective (and already locked) records count towards a
  statement; pending and voided records are excluded. statement_id links the
  record to the statement that consumed it; source_period keeps the original
  period when a recalculation was redirected after a lock.
- commission_statements: one row per (org, salesperson, period). Stores
  total_cents (sum of records), carry_in_cents (negative balance received from
  the previous statement), payable_cents, carry_over_cents (negative balance
  forwarded to the next month, always <= 0), auto_confirmed and the timestamps
  of every transition.
- commission_period_locks: one row per (org, period); created when finance
  locks a statement.
- commission_statement_events: append-only audit log of every transition.

## Business rules

Generation (job runs on day 3 at 02:00 Asia/Shanghai, or POST /generate):

1. For each salesperson with records in the previous month, create a draft
   statement with total_cents = sum of effective and locked records
   (pending and voided are excluded).
2. carry_in_cents = carry_over_cents of that salesperson's latest earlier
   statement (0 when there is none).
3. payable_cents = max(0, total_cents + carry_in_cents).
4. carry_over_cents = min(0, total_cents + carry_in_cents), i.e. the negative
   remainder that the next statement will pick up.
5. Generation is idempotent: an existing statement for the same (salesperson,
   period) is skipped, and a locked period is refused with HTTP 409.

State machine: draft -> sent -> confirmed -> approved -> locked.
A sent statement can also go to disputed (reason required, 1..500 characters).
Only the salesperson named on the statement may confirm or dispute it; the
commission manager sends and approves; finance locks.

Send records due_at = sent_at + 5 working days (Mon-Fri, same time of day).
A daily sweep confirms every sent statement whose due_at has passed and sets
auto_confirmed = true. Manual confirmation sets auto_confirmed = false.

Locking a statement freezes the whole period for the org: every record of that
period becomes status=locked. A recalculation that targets a locked period is
written to the next unlocked month instead; the new record keeps the original
period in source_period and the response reports redirected=true.

There is no payment side effect anywhere in this service.

## API

Base prefix: /api/admin/commission

| Method | Path | Role | Purpose |
| --- | --- | --- | --- |
| POST | /records | manager, finance | create a commission record |
| GET | /records | any authenticated | list records (salesperson sees own) |
| POST | /records/{id}/void | manager, finance | void a record |
| POST | /records/{id}/effective | manager, finance | activate a pending record |
| POST | /records/recalculate | manager, finance | post a corrected amount (may redirect) |
| POST | /statements/generate | manager | generate drafts for a period |
| GET | /statements | any authenticated | list statements (salesperson sees own) |
| GET | /statements/{id} | any authenticated | detail with records and events |
| POST | /statements/{id}/send | manager | draft -> sent, sets due_at |
| POST | /statements/{id}/confirm | salesperson (owner) | sent -> confirmed |
| POST | /statements/{id}/dispute | salesperson (owner) | sent -> disputed |
| POST | /statements/{id}/approve | manager | confirmed -> approved |
| POST | /statements/{id}/lock | finance | approved -> locked, locks the period |
| POST | /statements/auto-confirm-sweep | manager, finance | run the auto-confirm job on demand |

Authentication is an S2-IAM stub: the gateway passes X-Actor-Id,
X-Actor-Roles (comma separated: salesperson, commission_manager, finance) and
optionally X-Org-Id. Replace app/iam.py:get_principal with the real token
introspection call; no other module knows about identity.

## Setup

Requirements: Python 3.11+, PostgreSQL 16 (the tests run against a real
database, not SQLite).

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt
```

Set the connection string (PowerShell example, use the real host and database):

```powershell
$env:COMMISSION_DATABASE_URL = "postgresql+psycopg://USER:PASSWORD@HOST:5432/DB"
```

Create the schema and start the API:

```bash
python -m alembic upgrade head
python -m uvicorn app.main:app --port 8080
```

Run the test suite (the fixture migrates a clean schema first):

```bash
python -m pytest -v
```

Expected result: 27 passed (see docs/TEST-OUTPUT.txt for the captured run).

Scheduler is disabled by default. Set COMMISSION_SCHEDULER_ENABLED=true to
start APScheduler inside the API process (generation on day 3 at 02:00,
auto-confirm sweep daily at 02:10, timezone from COMMISSION_SCHEDULER_TZ).
The same jobs can run out of process:

```bash
python -m app.jobs.monthly                 # generate last month
python -m app.jobs.monthly --period 2026-01
python -m app.jobs.monthly --sweep
```

## Acceptance criteria and evidence

| AC | Test module | What is asserted |
| --- | --- | --- |
| 1. only the owner may confirm or dispute | tests/test_ac1_permissions.py | own confirm 200; other salesperson 403 not_statement_owner; manager 403; list/detail scoped |
| 2. recalculation after lock lands in next month | tests/test_ac2_lock_period.py | lock sets every period record to locked; recalculate redirects 2026-01 to 2026-02, then 2026-02 to 2026-03; regenerate locked period 409 |
| 3. negative total gives payable 0 and carry to next month | tests/test_ac3_negative_carry.py | -50000 in January gives payable 0, carry_over -50000; February picks up carry_in -50000 and forwards -20000; March pays 80000 |
| 4. 5 working days auto-confirm | tests/test_ac4_auto_confirm.py | due_at is exactly 5 weekdays after send (weekend skipped); sweep before due does nothing; at due auto_confirmed=true; idempotent |

Two runnable artefacts back the table above:

- docs/TEST-OUTPUT.txt - raw `pytest -v` output (`27 passed`).
- docs/checks/ac-states.log - `python scripts/ac_evidence.py`, which drives
  the real ASGI app against PostgreSQL 16 and prints the measured value for
  every AC boundary (403/409 codes, carry figures, due_at instants).
- docs/checks/smoke.log - `powershell -File scripts\smoke.ps1`, which boots
  uvicorn on 127.0.0.1:8099, walks a full statement lifecycle over HTTP and
  shows the redirected recalculation.

## Evidence commands

```powershell
$env:COMMISSION_DATABASE_URL = "postgresql+psycopg://USER:PASSWORD@HOST:5432/DB"
.venv\Scripts\python.exe -m alembic upgrade head
.venv\Scripts\python.exe -m pytest -v
.venv\Scripts\python.exe scripts\ac_evidence.py
powershell -ExecutionPolicy Bypass -File scripts\smoke.ps1
```

## Assumptions and limits

- Working days are Monday-Friday. Public holidays are not configured; the
  helper in app/clock.py can be wrapped with a holiday calendar without
  changing the API.
- Identity, roles and org membership come from S2-IAM. This repository ships
  the header-based stub described above so the service is runnable on its own.
- Test data is fictional. The repository contains no customer name, no real
  personal data and no credentials.
- The service records amounts only; settlement and payment are out of scope.
- Alembic owns the schema; the app never calls create_all at runtime.