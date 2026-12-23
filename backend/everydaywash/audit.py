from decimal import Decimal

from fastapi import Request
from sqlalchemy.orm import Session

from everydaywash.models import AuditEvent


def _plain(v):
    if isinstance(v, Decimal):
        return str(v.normalize()) if v == v.to_integral() else str(v)
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return v


def diff(obj, data: dict) -> dict:
    """Apply data to obj and return {field: [old, new]} for what changed."""
    changes = {}
    for k, v in data.items():
        old = getattr(obj, k)
        if old != v and not (isinstance(old, Decimal) and v is not None and old == Decimal(str(v))):
            changes[k] = [_plain(old), _plain(v)]
            setattr(obj, k, v)
    return changes


def record(db: Session, tenant_id: int | None, user, action: str, entity: str, entity_id, summary: str,
           changes: dict | None = None, request: Request | None = None) -> None:
    db.add(AuditEvent(
        tenant_id=tenant_id, user_id=getattr(user, "id", None), user_name=getattr(user, "name", None),
        action=action, entity=entity, entity_id=str(entity_id) if entity_id is not None else None,
        summary=summary[:300], changes=changes or None,
        ip=request.client.host if request and request.client else None,
    ))
