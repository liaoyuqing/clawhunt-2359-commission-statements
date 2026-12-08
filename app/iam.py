"""IAM integration stub for S2-IAM.

In production this module is the only place that talks to S2-IAM: validate the
bearer token, load actor id / roles / org and return a Principal. For local
development and automated tests the stub reads the same fields from trusted
headers injected by the gateway:

    X-Actor-Id:    uuid of the logged-in user
    X-Actor-Roles: comma separated roles, e.g. "salesperson"
    X-Org-Id:      optional org uuid (falls back to COMMISSION_DEFAULT_ORG_ID)

Integration point: replace get_principal with a call to the S2-IAM token
introspection endpoint; every route depends on this function only.
"""
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from fastapi import Depends, Header, HTTPException, status

from app.config import get_settings

ROLE_SALESPERSON = "salesperson"
ROLE_COMMISSION_MANAGER = "commission_manager"
ROLE_FINANCE = "finance"


@dataclass(frozen=True)
class Principal:
    actor_id: UUID
    org_id: UUID
    roles: frozenset[str]

    def has_role(self, *roles: str) -> bool:
        return bool(self.roles.intersection(roles))


def get_principal(
    x_actor_id: str | None = Header(default=None, alias="X-Actor-Id"),
    x_actor_roles: str | None = Header(default=None, alias="X-Actor-Roles"),
    x_org_id: str | None = Header(default=None, alias="X-Org-Id"),
) -> Principal:
    if not x_actor_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "unauthenticated", "message": "X-Actor-Id header is required"},
        )
    try:
        actor_id = UUID(x_actor_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "unauthenticated", "message": "X-Actor-Id must be a UUID"},
        ) from exc
    roles = {item.strip() for item in (x_actor_roles or "").split(",") if item.strip()}
    if not roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "forbidden", "message": "no role assigned to the actor"},
        )
    settings = get_settings()
    try:
        org_id = UUID(x_org_id) if x_org_id else settings.default_org_id
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "invalid_org", "message": "X-Org-Id must be a UUID"},
        ) from exc
    return Principal(actor_id=actor_id, org_id=org_id, roles=frozenset(roles))


def require_roles(*allowed: str):
    def dependency(principal: Principal = Depends(get_principal)) -> Principal:
        if not principal.has_role(*allowed):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "forbidden",
                    "message": "role required: " + ", ".join(sorted(allowed)),
                },
            )
        return principal

    return dependency
