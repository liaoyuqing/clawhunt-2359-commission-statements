from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.config import get_settings
from app.db import get_session
from app.iam import (
    ROLE_COMMISSION_MANAGER,
    ROLE_FINANCE,
    ROLE_SALESPERSON,
    Principal,
    get_principal,
    require_roles,
)
from app.models import (
    STATUS_APPROVED,
    STATUS_CONFIRMED,
    STATUS_DISPUTED,
    STATUS_DRAFT,
    STATUS_LOCKED,
    STATUS_SENT,
    CommissionRecord,
    CommissionStatement,
    CommissionStatementEvent,
)
from app.schemas import (
    DisputeRequest,
    GenerateOut,
    GenerateRequest,
    RecordOut,
    StatementDetail,
    StatementEventOut,
    StatementPage,
    StatementSummary,
    SweepOut,
    TransitionNote,
)
from app.services.periods import previous_month_period
from app.services.statements import (
    approve_statement,
    auto_confirm_due,
    confirm_statement,
    dispute_statement,
    generate_for_period,
    get_statement,
    lock_statement,
    send_statement,
)

router = APIRouter(prefix="/statements", tags=["commission statements"])


def _detail(session: Session, statement: CommissionStatement) -> StatementDetail:
    records = (
        session.execute(
            select(CommissionRecord)
            .where(
                CommissionRecord.statement_id == statement.id,
                CommissionRecord.deleted_at.is_(None),
            )
            .order_by(CommissionRecord.created_at)
        )
        .scalars()
        .all()
    )
    events = (
        session.execute(
            select(CommissionStatementEvent)
            .where(CommissionStatementEvent.statement_id == statement.id)
            .order_by(CommissionStatementEvent.created_at)
        )
        .scalars()
        .all()
    )
    detail = StatementDetail.model_validate(statement)
    detail.records = [RecordOut.model_validate(row) for row in records]
    detail.events = [StatementEventOut.model_validate(row) for row in events]
    return detail


@router.post("/generate", response_model=GenerateOut)
def generate(
    payload: GenerateRequest | None = None,
    principal: Principal = Depends(require_roles(ROLE_COMMISSION_MANAGER)),
    session: Session = Depends(get_session),
) -> GenerateOut:
    settings = get_settings()
    now = utcnow()
    period = (payload.period if payload else None) or previous_month_period(
        now, settings.scheduler_timezone
    )
    period, created, skipped = generate_for_period(
        session, org_id=principal.org_id, period=period, actor=principal, now=now
    )
    return GenerateOut(
        period=period,
        created=[StatementSummary.model_validate(item) for item in created],
        skipped_salesperson_ids=skipped,
    )


@router.post("/auto-confirm-sweep", response_model=SweepOut)
def sweep(
    principal: Principal = Depends(require_roles(ROLE_COMMISSION_MANAGER, ROLE_FINANCE)),
    session: Session = Depends(get_session),
) -> SweepOut:
    ids = auto_confirm_due(session, principal.org_id, utcnow())
    return SweepOut(auto_confirmed=len(ids), statement_ids=ids)


@router.get("", response_model=StatementPage)
def list_statements(
    period: str | None = Query(default=None, pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$"),
    status_filter: str | None = Query(default=None, alias="status"),
    salesperson_id: UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(get_principal),
    session: Session = Depends(get_session),
) -> StatementPage:
    query = select(CommissionStatement).where(
        CommissionStatement.org_id == principal.org_id,
        CommissionStatement.deleted_at.is_(None),
    )
    if principal.has_role(ROLE_SALESPERSON) and not principal.has_role(
        ROLE_COMMISSION_MANAGER, ROLE_FINANCE
    ):
        query = query.where(CommissionStatement.salesperson_id == principal.actor_id)
    elif salesperson_id is not None:
        query = query.where(CommissionStatement.salesperson_id == salesperson_id)
    if period is not None:
        query = query.where(CommissionStatement.period == period)
    if status_filter is not None:
        query = query.where(CommissionStatement.status == status_filter)

    total = session.execute(select(func.count()).select_from(query.subquery())).scalar_one()
    rows = (
        session.execute(
            query.order_by(
                CommissionStatement.period.desc(), CommissionStatement.created_at.desc()
            )
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    return StatementPage(
        items=[StatementSummary.model_validate(row) for row in rows],
        total=int(total),
        limit=limit,
        offset=offset,
    )


@router.get("/{statement_id}", response_model=StatementDetail)
def get_detail(
    statement_id: UUID,
    principal: Principal = Depends(get_principal),
    session: Session = Depends(get_session),
) -> StatementDetail:
    statement = get_statement(session, statement_id, principal.org_id)
    if principal.has_role(ROLE_SALESPERSON) and not principal.has_role(
        ROLE_COMMISSION_MANAGER, ROLE_FINANCE
    ):
        if statement.salesperson_id != principal.actor_id:
            from app.errors import DomainError

            raise DomainError(
                403, "not_statement_owner", "salesperson may only read own statements"
            )
    return _detail(session, statement)


@router.post("/{statement_id}/send", response_model=StatementDetail)
def send(
    statement_id: UUID,
    payload: TransitionNote | None = None,
    principal: Principal = Depends(require_roles(ROLE_COMMISSION_MANAGER)),
    session: Session = Depends(get_session),
) -> StatementDetail:
    statement = send_statement(session, statement_id, principal.org_id, principal)
    return _detail(session, statement)


@router.post("/{statement_id}/confirm", response_model=StatementDetail)
def confirm(
    statement_id: UUID,
    payload: TransitionNote | None = None,
    principal: Principal = Depends(require_roles(ROLE_SALESPERSON)),
    session: Session = Depends(get_session),
) -> StatementDetail:
    statement = confirm_statement(session, statement_id, principal.org_id, principal)
    return _detail(session, statement)


@router.post("/{statement_id}/dispute", response_model=StatementDetail)
def dispute(
    statement_id: UUID,
    payload: DisputeRequest,
    principal: Principal = Depends(require_roles(ROLE_SALESPERSON)),
    session: Session = Depends(get_session),
) -> StatementDetail:
    statement = dispute_statement(
        session, statement_id, principal.org_id, principal, payload.reason
    )
    return _detail(session, statement)


@router.post("/{statement_id}/approve", response_model=StatementDetail)
def approve(
    statement_id: UUID,
    payload: TransitionNote | None = None,
    principal: Principal = Depends(require_roles(ROLE_COMMISSION_MANAGER)),
    session: Session = Depends(get_session),
) -> StatementDetail:
    statement = approve_statement(session, statement_id, principal.org_id, principal)
    return _detail(session, statement)


@router.post("/{statement_id}/lock", response_model=StatementDetail)
def lock(
    statement_id: UUID,
    payload: TransitionNote | None = None,
    principal: Principal = Depends(require_roles(ROLE_FINANCE)),
    session: Session = Depends(get_session),
) -> StatementDetail:
    statement = lock_statement(session, statement_id, principal.org_id, principal)
    return _detail(session, statement)
