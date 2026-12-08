"""APScheduler wiring: monthly generation and daily auto-confirm sweep."""
from __future__ import annotations

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app.config import get_settings
from app.jobs.monthly import generate_previous_month, sweep_auto_confirm

_scheduler: BackgroundScheduler | None = None


def start_scheduler() -> BackgroundScheduler:
    global _scheduler
    if _scheduler is not None:
        return _scheduler
    settings = get_settings()
    scheduler = BackgroundScheduler(timezone=settings.scheduler_timezone)
    scheduler.add_job(
        generate_previous_month,
        CronTrigger(day=3, hour=2, minute=0, timezone=settings.scheduler_timezone),
        id="monthly_statement_generation",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        sweep_auto_confirm,
        CronTrigger(hour=2, minute=10, timezone=settings.scheduler_timezone),
        id="daily_auto_confirm_sweep",
        replace_existing=True,
        max_instances=1,
    )
    scheduler.start()
    _scheduler = scheduler
    return scheduler


def shutdown_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
