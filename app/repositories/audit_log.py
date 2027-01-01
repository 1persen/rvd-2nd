"""
Audit log repository — append-only records of sensitive actions.
"""
from datetime import datetime
from typing import Optional, Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.enums.audit_actor import AuditActor
from app.models.audit_log import AuditLog

# ---------------------------------------------------------------------------
# F1-4: severity/category classification.
# classify() is pure (no I/O) and lives at the lowest layer so EVERY audit
# writer (audit_service.record, AuditMiddleware, auth_service) is classified
# automatically through the single create_audit_log choke point — without a
# circular import (the service imports this repo, never the reverse).
# ---------------------------------------------------------------------------

# Curated mapping for explicitly-written actions (audit report §3).
# action -> (severity, category)
_ACTION_CLASSIFICATION = {
    "admin.login": ("info", "auth"),
    "user.create": ("warning", "auth"),
    "event.create": ("info", "data"),
    "event.update": ("info", "data"),
    "event.delete": ("warning", "data"),
    "team.create": ("info", "data"),
    "team.update": ("info", "data"),
    "team.delete": ("warning", "data"),
    "team.import": ("warning", "data"),
    "vote.created": ("info", "payment"),
    "payment.manual_resolve": ("critical", "payment"),
    "payment.refund.success": ("warning", "payment"),
    "payment.refund.rejected": ("warning", "payment"),
    "payment.refund.uncertain": ("critical", "payment"),
    # F1-3 follow-up (not in the original curated list): admin replayed a
    # payment callback — material money-adjacent action worth surfacing.
    "webhook.retry": ("warning", "payment"),
}

# Middleware rows use action "{METHOD} /api/v1/{segment}/..."; category is
# derived from the path segment AFTER /api/v1 (parts[3], not the buggy
# entity_type=parts[2]=="v1").
_PATH_SEGMENT_CATEGORY = {"auth": "auth", "payments": "payment"}


def classify(action: str, detail: Optional[dict] = None) -> tuple[str, str]:
    """Map an audit action to its (severity, category).

    Curated actions use the explicit table. Middleware actions
    ("{METHOD} /api/v1/...") derive category from the path segment and
    severity from detail.status_code (2xx/None=info, 4xx=warning, 5xx=critical).
    Unknown actions fall back to the neutral bucket (info, system).
    """
    action = action or ""
    exact = _ACTION_CLASSIFICATION.get(action)
    if exact is not None:
        return exact

    head, _, path = action.partition(" ")
    if head.isupper() and path.startswith("/api/v1/"):
        segment = path[len("/api/v1/"):].split("/", 1)[0]
        category = _PATH_SEGMENT_CATEGORY.get(segment, "data")
        status_code = None
        if isinstance(detail, dict):
            raw = detail.get("status_code")
            if isinstance(raw, int) and not isinstance(raw, bool):
                status_code = raw
        if status_code is None:
            severity = "info"
        elif status_code >= 500:
            severity = "critical"
        elif status_code >= 400:
            severity = "warning"
        else:
            severity = "info"
        return severity, category

    return "info", "system"


async def create_audit_log(
    session: AsyncSession,
    *,
    action: str,
    actor_type: Optional[AuditActor] = None,
    actor_name: Optional[str] = None,
    request_id: Optional[str] = None,
    entity_type: Optional[str] = None,
    entity_id: Optional[str] = None,
    detail: Optional[dict] = None,
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
) -> AuditLog:
    severity, category = classify(action, detail)
    log = AuditLog(
        action=action,
        actor_type=actor_type,
        actor_name=actor_name,
        request_id=request_id,
        entity_type=entity_type,
        entity_id=entity_id,
        detail=detail,
        severity=severity,
        category=category,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    session.add(log)
    await session.flush()
    return log


async def count_audit_logs(
    session: AsyncSession,
    action: Optional[str] = None,
    entity_id: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    severity: Optional[str] = None,
    category: Optional[str] = None,
) -> int:
    """Count audit logs with optional filters for pagination metadata."""
    stmt = select(func.count(AuditLog.id)).where(AuditLog.deleted_at.is_(None))
    if action:
        stmt = stmt.where(AuditLog.action == action)
    if severity:
        stmt = stmt.where(AuditLog.severity == severity)
    if category:
        stmt = stmt.where(AuditLog.category == category)
    if entity_id:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    if start_date:
        try:
            start_dt = datetime.fromisoformat(start_date)
            stmt = stmt.where(AuditLog.created_at >= start_dt)
        except ValueError:
            pass
    if end_date:
        try:
            end_dt = datetime.fromisoformat(end_date)
            stmt = stmt.where(AuditLog.created_at <= end_dt)
        except ValueError:
            pass
    result = await session.execute(stmt)
    return result.scalar_one()


async def list_audit_logs(
    session: AsyncSession,
    limit: int = 50,
    offset: int = 0,
    action: Optional[str] = None,
    entity_id: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    severity: Optional[str] = None,
    category: Optional[str] = None,
) -> Sequence[AuditLog]:
    stmt = select(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit).offset(offset)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    if severity:
        stmt = stmt.where(AuditLog.severity == severity)
    if category:
        stmt = stmt.where(AuditLog.category == category)
    if entity_id:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    if start_date:
        try:
            start_dt = datetime.fromisoformat(start_date)
            stmt = stmt.where(AuditLog.created_at >= start_dt)
        except ValueError:
            pass
    if end_date:
        try:
            end_dt = datetime.fromisoformat(end_date)
            stmt = stmt.where(AuditLog.created_at <= end_dt)
        except ValueError:
            pass
    result = await session.execute(stmt)
    return result.scalars().all()
