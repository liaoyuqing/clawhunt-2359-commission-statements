from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_session
from app.errors import DomainError
from app.iam import (
    ROLE_COMMISSION_MANAGER,
    ROLE_FINANCE,
    ROLE_SALESPERSON,
    Principal,
    get_principal,
    require_roles,
)
from app.models import (
    RECORD_EFFECTIVE,
    RECORD_LOCKED,
    RECORD_PENDING,
    RECORD_VOIDED,
    STATUS_DRAFT,
    CommissionRecord,
    CommissionStatement,
)
from app.schemas import (
    RecalculateOut,
    RecalculateRequest,
    RecordCreate,
    RecordOut,
    RecordPage,
)
from app.services.statements import recalculate_record, recompute_statement_totals

router = APIRouter(prefix="/records", tags=["commission records"])


def _record_or_404(session: Session, record_id: UUID, org_id: UUID) -> CommissionRecord:
    record = session.execute(
        select(CommissionRecord).where(
            CommissionRecord.id == record_id,
            CommissionRecord.org_id == org_id,
            CommissionRecord.deleted_at.is_(None),
        )
    ).scalar_one_or_none()
    if record is None:
        raise DomainError(404, "record_not_found", "record not found")
    return record


def _refresh_draft_statement(session: Session, record: CommissionRecord) -> None:
    if record.statement_id is None:
        return
    statement = session.get(CommissionStatement, record.statement_id)
    if statement is not None and statement.status == STATUS_DRAFT:
        recompute_statement_totals(session, statement)


@router.post("", response_model=RecordOut, status_code=201)
def create_record(
    payload: RecordCreate,
    principal: Principal = Depends(require_roles(ROLE_COMMISSION_MANAGER, ROLE_FINANCE)),
    session: Session = Depends(get_session),
) -> RecordOut:
    record = CommissionRecord(
        org_id=principal.org_id,
        salesperson_id=payload.salesperson_id,
        period=payload.period,
        amount_cents=payload.amount_cents,
        status=payload.status,
        note=payload.note,
        created_by=principal.actor_id,
    )
    session.add(record)
    session.commit()
    session.refresh(record)
    return RecordOut.model_validate(record)


@router.get("", response_model=RecordPage)
def list_records(
    period: str | None = Query(default=None, pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$"),
    salesperson_id: UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(get_principal),
    session: Session = Depends(get_session),
) -> RecordPage:
    query = select(CommissionRecord).where(
        CommissionRecord.org_id == principal.org_id,
        CommissionRecord.deleted_at.is_(None),
    )
    if principal.has_role(ROLE_SALESPERSON) and not principal.has_role(
        ROLE_COMMISSION_MANAGER, ROLE_FINANCE
    ):
        query = query.where(CommissionRecord.salesperson_id == principal.actor_id)
    elif salesperson_id is not None:
        query = query.where(CommissionRecord.salesperson_id == salesperson_id)
    if period is not None:
        query = query.where(CommissionRecord.period == period)
    if status_filter is not None:
        query = query.where(CommissionRecord.status == status_filter)

    total = session.execute(select(func.count()).select_from(query.subquery())).scalar_one()
    rows = (
        session.execute(
            query.order_by(CommissionRecord.created_at.desc()).limit(limit).offset(offset)
        )
        .scalars()
        .all()
    )
    return RecordPage(
        items=[RecordOut.model_validate(row) for row in rows],
        total=int(total),
        limit=limit,
        offset=offset,
    )


@router.post("/{record_id}/void", response_model=RecordOut)
def void_record(
    record_id: UUID,
    principal: Principal = Depends(require_roles(ROLE_COMMISSION_MANAGER, ROLE_FINANCE)),
    session: Session = Depends(get_session),
) -> RecordOut:
    record = _record_or_404(session, record_id, principal.org_id)
    if record.status == RECORD_LOCKED:
        raise DomainError(409, "record_locked", "locked records are read-only")
    if record.status == RECORD_VOIDED:
        raise DomainError(409, "invalid_transition", "record is already voided")
    record.status = RECORD_VOIDED
    _refresh_draft_statement(session, record)
    session.commit()
    session.refresh(record)
    return RecordOut.model_validate(record)


@router.post("/{record_id}/effective", response_model=RecordOut)
def activate_record(
    record_id: UUID,
    principal: Principal = Depends(require_roles(ROLE_COMMISSION_MANAGER, ROLE_FINANCE)),
    session: Session = Depends(get_session),
) -> RecordOut:
    record = _record_or_404(session, record_id, principal.org_id)
    if record.status == RECORD_LOCKED:
        raise DomainError(409, "record_locked", "locked records are read-only")
    if record.status == RECORD_EFFECTIVE:
        raise DomainError(409, "invalid_transition", "record is already effective")
    previous = record.status
    record.status = RECORD_EFFECTIVE
    _refresh_draft_statement(session, record)
    session.commit()
    session.refresh(record)
    return RecordOut.model_validate(record)


@router.post("/recalculate", response_model=RecalculateOut)
def recalculate(
    payload: RecalculateRequest,
    principal: Principal = Depends(require_roles(ROLE_COMMISSION_MANAGER, ROLE_FINANCE)),
    session: Session = Depends(get_session),
) -> RecalculateOut:
    record, target_period, redirected = recalculate_record(
        session,
        org_id=principal.org_id,
        salesperson_id=payload.salesperson_id,
        period=payload.period,
        amount_cents=payload.amount_cents,
        note=payload.note,
        actor=principal,
    )
    return RecalculateOut(
        record=RecordOut.model_validate(record),
        requested_period=payload.period,
        target_period=target_period,
        redirected=redirected,
        period_locked=redirected,
    )
