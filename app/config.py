from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from uuid import UUID

DEFAULT_ORG_ID = UUID("00000000-0000-0000-0000-000000000001")


@dataclass(frozen=True)
class Settings:
    database_url: str
    default_org_id: UUID
    scheduler_enabled: bool
    scheduler_timezone: str
    auto_confirm_business_days: int


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    database_url = os.environ.get("COMMISSION_DATABASE_URL", "").strip()
    if not database_url:
        raise RuntimeError(
            "COMMISSION_DATABASE_URL is not set. "
            "Export a PostgreSQL 16 connection URL before starting the service."
        )
    org_raw = os.environ.get("COMMISSION_DEFAULT_ORG_ID", "").strip()
    default_org_id = UUID(org_raw) if org_raw else DEFAULT_ORG_ID
    days_raw = os.environ.get("COMMISSION_AUTO_CONFIRM_BUSINESS_DAYS", "5").strip() or "5"
    return Settings(
        database_url=database_url,
        default_org_id=default_org_id,
        scheduler_enabled=_env_bool("COMMISSION_SCHEDULER_ENABLED", False),
        scheduler_timezone=os.environ.get("COMMISSION_SCHEDULER_TZ", "Asia/Shanghai"),
        auto_confirm_business_days=int(days_raw),
    )
