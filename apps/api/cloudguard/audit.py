import logging
import uuid

from fastapi import Request
from sqlalchemy.orm import Session

from .models import AuditLog

log = logging.getLogger("cloudguard.audit")

_SENSITIVE = {"password", "token", "secret", "credential", "card", "authorization"}


def _clean(meta: dict | None) -> dict | None:
    if not meta:
        return None
    return {k: v for k, v in meta.items() if not any(s in k.lower() for s in _SENSITIVE)}


def record(
    db: Session,
    action: str,
    *,
    request: Request | None = None,
    org_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
    actor_type: str = "user",
    resource_type: str | None = None,
    resource_id: object | None = None,
    meta: dict | None = None,
) -> None:
    """Adds an audit row to the current transaction (caller commits)."""
    ip = rid = None
    if request is not None:
        rid = getattr(request.state, "request_id", None)
        ip = request.headers.get("x-real-ip") or (request.client.host if request.client else None)
    db.add(
        AuditLog(
            organization_id=org_id,
            actor_user_id=actor_id,
            actor_type=actor_type,
            action=action,
            resource_type=resource_type,
            resource_id=str(resource_id) if resource_id is not None else None,
            request_id=rid,
            ip=ip,
            meta=_clean(meta),
        )
    )
    log.info("audit", extra={"action": action, "org_id": str(org_id) if org_id else None, "resource_type": resource_type})
