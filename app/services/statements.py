from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.clock import add_business_days, utcnow
from app.config import get_settings
from app.errors import DomainError
from app.iam import Principal
from app.models import (
    RECORD_EFFECTIVE,
    RECORD_LOCKED,
    STATUS_APPROVED,
    STATUS_CONFIRMED,
    STATUS_DISPUTED,
    STATUS_DRAFT,
    STATUS_LOCKED,
    STATUS_SENT,
    CommissionPeriodLock,
    CommissionRecord,
    CommissionStatement,
    CommissionStatementEvent,
)
from app.services.periods import is_period_locked, next_unlocked_period


def get_statement(
    session: Session,
    statement_id: UUID,
    org_id: UUID,
    *,
    for_update: bool = False,
) -> CommissionStatement:
    query = select(CommissionStatement).where(
        CommissionStatement.id == statement_id,
        CommissionStatement.org_id == org_id,
        CommissionStatement.deleted_at.is_(None),
    )
    if for_update:
        query = query.with_for_update()
    statement = session.execute(query).scalar_one_or_none()
    if statement is None:
        raise DomainError(404, "statement_not_found", "statement not found")
    return statement


def _record_event(
    session: Session,
    statement: CommissionStatement,
    *,
    action: str,
    actor: Principal | None,
    from_status: str | None,
    to_status: str | None,
    note: str | None = None,
    payload: dict | None = None,
) -> None:
    session.add(
        CommissionStatementEvent(
            statement_id=statement.id,
            action=action,
            from_status=from_status,
            to_status=to_status,
            actor_id=actor.actor_id if actor else None,
            actor_role=",".join(sorted(actor.roles)) if actor else None,
            note=note,
            payload=payload,
        )
    )


def _ensure_not_locked(statement: CommissionStatement) -> None:
    if statement.status == STATUS_LOCKED:
        raise DomainError(409, "statement_locked", "statement is locked and read-only")


def _latest_prior_carry_over(
    session: Session, org_id: UUID, salesperson_id: UUID, period: str
) -> int:
    query = (
        select(CommissionStatement.carry_over_cents)
        .where(
            CommissionStatement.org_id == org_id,
            CommissionStatement.salesperson_id == salesperson_id,
            CommissionStatement.period < period,
            CommissionStatement.deleted_at.is_(None),
        )
        .order_by(CommissionStatement.period.desc())
        .limit(1)
    )
    value = session.execute(query).scalar_one_or_none()
    return int(value or 0)


def compute_amounts(total_cents: int, carry_in_cents: int) -> tuple[int, int]:
    """Return (payable_cents, carry_over_cents) for a statement.

    payable = max(0, total + carry_in); the negative remainder is forwarded to
    the following month as carry_over (<= 0).
    """
    net = int(total_cents) + int(carry_in_cents)
    payable = max(0, net)
    carry_over = min(0, net)
    return payable, carry_over


def generate_for_period(
    session: Session,
    *,
    org_id: UUID,
    period: str,
    actor: Principal,
    now: datetime | None = None,
) -> tuple[str, list[CommissionStatement], list[UUID]]:
    """Create draft statements for every salesperson with records in *period*.

    Idempotent: an existing statement for (salesperson, period) is skipped.
    A locked period cannot be regenerated.
    """
    now = now or utcnow()
    if is_period_locked(session, org_id, period):
        raise DomainError(
            409,
            "period_locked",
            "period " + period + " is locked; recalculation must target a later period",
        )

    rows = session.execute(
        select(
            CommissionRecord.salesperson_id,
            func.coalesce(func.sum(CommissionRecord.amount_cents), 0),
        )
        .where(
            CommissionRecord.org_id == org_id,
            CommissionRecord.period == period,
            CommissionRecord.deleted_at.is_(None),
            CommissionRecord.status.in_([RECORD_EFFECTIVE, RECORD_LOCKED]),
        )
        .group_by(CommissionRecord.salesperson_id)
    ).all()

    created: list[CommissionStatement] = []
    skipped: list[UUID] = []
    for salesperson_id, total_cents in rows:
        existing = session.execute(
            select(CommissionStatement.id).where(
                CommissionStatement.org_id == org_id,
                CommissionStatement.salesperson_id == salesperson_id,
                CommissionStatement.period == period,
                CommissionStatement.deleted_at.is_(None),
            )
        ).first()
        if existing is not None:
            skipped.append(salesperson_id)
            continue

        carry_in = _latest_prior_carry_over(session, org_id, salesperson_id, period)
        payable, carry_over = compute_amounts(int(total_cents), carry_in)
        statement = CommissionStatement(
            org_id=org_id,
            site_id=None,
            salesperson_id=salesperson_id,
            period=period,
            status=STATUS_DRAFT,
            total_cents=int(total_cents),
            carry_in_cents=carry_in,
            payable_cents=payable,
            carry_over_cents=carry_over,
            auto_confirmed=False,
            created_by=actor.actor_id,
        )
        session.add(statement)
        session.flush()
        session.execute(
            update(CommissionRecord)
            .where(
                CommissionRecord.org_id == org_id,
                CommissionRecord.salesperson_id == salesperson_id,
                CommissionRecord.period == period,
                CommissionRecord.deleted_at.is_(None),
                CommissionRecord.statement_id.is_(None),
                CommissionRecord.status.in_([RECORD_EFFECTIVE, RECORD_LOCKED]),
            )
            .values(statement_id=statement.id)
            .execution_options(synchronize_session=False)
        )
        _record_event(
            session,
            statement,
            action="generated",
            actor=actor,
            from_status=None,
            to_status=STATUS_DRAFT,
            payload={
                "period": period,
                "total_cents": int(total_cents),
                "carry_in_cents": carry_in,
                "payable_cents": payable,
                "carry_over_cents": carry_over,
            },
        )
        created.append(statement)

    session.commit()
    for statement in created:
        session.refresh(statement)
    return period, created, skipped


def send_statement(
    session: Session, statement_id: UUID, org_id: UUID, actor: Principal, now: datetime | None = None
) -> CommissionStatement:
    now = now or utcnow()
    statement = get_statement(session, statement_id, org_id, for_update=True)
    _ensure_not_locked(statement)
    if statement.status != STATUS_DRAFT:
        raise DomainError(
            409,
            "invalid_transition",
            "send requires a draft statement, current status is " + statement.status,
        )
    settings = get_settings()
    statement.status = STATUS_SENT
    statement.sent_at = now
    statement.sent_by = actor.actor_id
    statement.due_at = add_business_days(now, settings.auto_confirm_business_days)
    _record_event(
        session,
        statement,
        action="sent",
        actor=actor,
        from_status=STATUS_DRAFT,
        to_status=STATUS_SENT,
        payload={"due_at": statement.due_at.isoformat()},
    )
    session.commit()
    session.refresh(statement)
    return statement


def _ensure_owner(statement: CommissionStatement, actor: Principal) -> None:
    if statement.salesperson_id != actor.actor_id:
        raise DomainError(
            403,
            "not_statement_owner",
            "only the salesperson named on the statement may act on it",
        )


def confirm_statement(
    session: Session,
    statement_id: UUID,
    org_id: UUID,
    actor: Principal,
    now: datetime | None = None,
) -> CommissionStatement:
    now = now or utcnow()
    statement = get_statement(session, statement_id, org_id, for_update=True)
    _ensure_not_locked(statement)
    _ensure_owner(statement, actor)
    if statement.status != STATUS_SENT:
        raise DomainError(
            409,
            "invalid_transition",
            "confirm requires a sent statement, current status is " + statement.status,
        )
    statement.status = STATUS_CONFIRMED
    statement.confirmed_at = now
    statement.auto_confirmed = False
    _record_event(
        session,
        statement,
        action="confirmed",
        actor=actor,
        from_status=STATUS_SENT,
        to_status=STATUS_CONFIRMED,
    )
    session.commit()
    session.refresh(statement)
    return statement


def dispute_statement(
    session: Session,
    statement_id: UUID,
    org_id: UUID,
    actor: Principal,
    reason: str,
    now: datetime | None = None,
) -> CommissionStatement:
    now = now or utcnow()
    statement = get_statement(session, statement_id, org_id, for_update=True)
    _ensure_not_locked(statement)
    _ensure_owner(statement, actor)
    if statement.status != STATUS_SENT:
        raise DomainError(
            409,
            "invalid_transition",
            "dispute requires a sent statement, current status is " + statement.status,
        )
    cleaned = (reason or "").strip()
    if not cleaned or len(cleaned) > 500:
        raise DomainError(422, "invalid_reason", "dispute reason must be 1..500 characters")
    statement.status = STATUS_DISPUTED
    statement.dispute_reason = cleaned
    statement.disputed_at = now
    _record_event(
        session,
        statement,
        action="disputed",
        actor=actor,
        from_status=STATUS_SENT,
        to_status=STATUS_DISPUTED,
        note=cleaned,
    )
    session.commit()
    session.refresh(statement)
    return statement


def approve_statement(
    session: Session, statement_id: UUID, org_id: UUID, actor: Principal, now: datetime | None = None
) -> CommissionStatement:
    now = now or utcnow()
    statement = get_statement(session, statement_id, org_id, for_update=True)
    _ensure_not_locked(statement)
    if statement.status != STATUS_CONFIRMED:
        raise DomainError(
            409,
            "invalid_transition",
            "approve requires a confirmed statement, current status is " + statement.status,
        )
    statement.status = STATUS_APPROVED
    statement.approved_at = now
    statement.approved_by = actor.actor_id
    _record_event(
        session,
        statement,
        action="approved",
        actor=actor,
        from_status=STATUS_CONFIRMED,
        to_status=STATUS_APPROVED,
    )
    session.commit()
    session.refresh(statement)
    return statement


def lock_statement(
    session: Session, statement_id: UUID, org_id: UUID, actor: Principal, now: datetime | None = None
) -> CommissionStatement:
    """Finance lock: freeze the statement and every record of that period."""
    now = now or utcnow()
    statement = get_statement(session, statement_id, org_id, for_update=True)
    _ensure_not_locked(statement)
    if statement.status != STATUS_APPROVED:
        raise DomainError(
            409,
            "invalid_transition",
            "lock requires an approved statement, current status is " + statement.status,
        )
    statement.status = STATUS_LOCKED
    statement.locked_at = now
    statement.locked_by = actor.actor_id

    period_lock = session.execute(
        select(CommissionPeriodLock).where(
            CommissionPeriodLock.org_id == org_id,
            CommissionPeriodLock.period == statement.period,
        )
    ).scalar_one_or_none()
    if period_lock is None:
        period_lock = CommissionPeriodLock(
            org_id=org_id,
            period=statement.period,
            statement_id=statement.id,
            locked_by=actor.actor_id,
            locked_at=now,
            created_by=actor.actor_id,
        )
        session.add(period_lock)
    else:
        period_lock.statement_id = statement.id
        period_lock.locked_by = actor.actor_id
        period_lock.locked_at = now

    session.execute(
        update(CommissionRecord)
        .where(
            CommissionRecord.org_id == org_id,
            CommissionRecord.period == statement.period,
            CommissionRecord.deleted_at.is_(None),
        )
        .values(status=RECORD_LOCKED, locked_at=now)
        .execution_options(synchronize_session=False)
    )
    _record_event(
        session,
        statement,
        action="locked",
        actor=actor,
        from_status=STATUS_APPROVED,
        to_status=STATUS_LOCKED,
        payload={"period": statement.period},
    )
    session.commit()
    session.refresh(statement)
    return statement


def auto_confirm_due(
    session: Session, org_id: UUID, now: datetime | None = None
) -> list[UUID]:
    """Confirm every sent statement whose 5-working-day window has elapsed."""
    now = now or utcnow()
    statements = (
        session.execute(
            select(CommissionStatement)
            .where(
                CommissionStatement.org_id == org_id,
                CommissionStatement.status == STATUS_SENT,
                CommissionStatement.due_at.is_not(None),
                CommissionStatement.due_at <= now,
                CommissionStatement.deleted_at.is_(None),
            )
            .with_for_update(skip_locked=True)
        )
        .scalars()
        .all()
    )
    confirmed_ids: list[UUID] = []
    for statement in statements:
        statement.status = STATUS_CONFIRMED
        statement.auto_confirmed = True
        statement.confirmed_at = now
        _record_event(
            session,
            statement,
            action="auto_confirmed",
            actor=None,
            from_status=STATUS_SENT,
            to_status=STATUS_CONFIRMED,
            payload={"due_at": statement.due_at.isoformat()},
        )
        confirmed_ids.append(statement.id)
    session.commit()
    return confirmed_ids


def recompute_statement_totals(session: Session, statement: CommissionStatement) -> None:
    """Recompute totals from the records currently attached to a draft statement."""
    total = session.execute(
        select(func.coalesce(func.sum(CommissionRecord.amount_cents), 0)).where(
            CommissionRecord.statement_id == statement.id,
            CommissionRecord.deleted_at.is_(None),
            CommissionRecord.status.in_([RECORD_EFFECTIVE, RECORD_LOCKED]),
        )
    ).scalar_one()
    payable, carry_over = compute_amounts(int(total), statement.carry_in_cents)
    statement.total_cents = int(total)
    statement.payable_cents = payable
    statement.carry_over_cents = carry_over
    session.flush()


def recalculate_record(
    session: Session,
    *,
    org_id: UUID,
    salesperson_id: UUID,
    period: str,
    amount_cents: int,
    note: str | None,
    actor: Principal,
    now: datetime | None = None,
) -> tuple[CommissionRecord, str, bool]:
    """Post a corrected record for *period*.

    When the period is already locked the correction can no longer change that
    period, so the record is written to the next unlocked month instead.
    Returns (record, target_period, redirected).
    """
    now = now or utcnow()
    locked = is_period_locked(session, org_id, period)
    target_period = next_unlocked_period(session, org_id, period) if locked else period

    record = CommissionRecord(
        org_id=org_id,
        salesperson_id=salesperson_id,
        period=target_period,
        amount_cents=int(amount_cents),
        status=RECORD_EFFECTIVE,
        source_period=period if locked else None,
        note=note,
        created_by=actor.actor_id,
    )
    session.add(record)
    session.flush()

    statement = session.execute(
        select(CommissionStatement).where(
            CommissionStatement.org_id == org_id,
            CommissionStatement.salesperson_id == salesperson_id,
            CommissionStatement.period == target_period,
            CommissionStatement.deleted_at.is_(None),
        )
    ).scalar_one_or_none()
    if statement is not None and statement.status == STATUS_DRAFT:
        record.statement_id = statement.id
        recompute_statement_totals(session, statement)
        _record_event(
            session,
            statement,
            action="recalculated",
            actor=actor,
            from_status=STATUS_DRAFT,
            to_status=STATUS_DRAFT,
            note=note,
            payload={"source_period": period, "amount_cents": int(amount_cents)},
        )
    session.commit()
    session.refresh(record)
    return record, target_period, locked
