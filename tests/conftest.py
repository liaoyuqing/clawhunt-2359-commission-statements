from __future__ import annotations

import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[1]
DB_URL = os.environ.get("COMMISSION_DATABASE_URL", "").strip()
if not DB_URL:
    raise RuntimeError(
        "COMMISSION_DATABASE_URL must point to a PostgreSQL 16 database before running tests"
    )

from app.main import app  # noqa: E402

TRUNCATE_SQL = (
    "TRUNCATE commission_statement_events, commission_records, "
    "commission_period_locks, commission_statements RESTART IDENTITY CASCADE"
)


@pytest.fixture(scope="session")
def engine():
    eng = create_engine(DB_URL, future=True)
    yield eng
    eng.dispose()


@pytest.fixture(scope="session", autouse=True)
def migrated_schema(engine):
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", DB_URL.replace("%", "%%"))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    yield


def _truncate(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text(TRUNCATE_SQL))


@pytest.fixture(autouse=True)
def clean_database(engine):
    _truncate(engine)
    yield
    _truncate(engine)


@pytest.fixture()
def client():
    with TestClient(app) as test_client:
        yield test_client
