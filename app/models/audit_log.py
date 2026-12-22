"""Audit log model — append-only trail for sensitive admin actions.
Automatically written by the audit middleware; never edited or deleted.
"""
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, Enum, Index, JSON, String, desc
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.enums.audit_actor import AuditActor
from app.models.mixins import SoftDeleteMixin, UUIDMixin
from app.utils import new_id


class AuditLog(UUIDMixin, SoftDeleteMixin, Base):
    __tablename__ = "audit_logs"

    id: Mapped[str] = mapped_column(
        String(40), primary_key=True, default=lambda: new_id("alog")
    )

    actor_type: Mapped[Optional[AuditActor]] = mapped_column(
        Enum(AuditActor, name="audit_actor", create_type=False),
        nullable=True,
        index=True,
    )

    actor_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    request_id: Mapped[Optional[str]] = mapped_column(String(40), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    entity_type: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    entity_id: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    detail: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)

    # Derived classification (F1-4): set automatically by
    # app.repositories.audit_log.classify() at the create_audit_log choke point.
    # Plain String(20) instead of a PG Enum (same reasoning as audit_actor's
    # create_type=False) — validation lives in classify() + router Query.
    severity: Mapped[str] = mapped_column(
        String(20), nullable=False, index=True, default="info"
    )
    category: Mapped[str] = mapped_column(
        String(20), nullable=False, index=True, default="system"
    )

    ip_address: Mapped[Optional[str]] = mapped_column(String(45), nullable=True)
    user_agent: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=datetime.utcnow,
        nullable=False,
        index=True,
    )

    __table_args__ = (
        Index("ix_audit_logs_action_created", action, desc(created_at)),
        Index("ix_audit_logs_entity_created", entity_id, desc(created_at)),
    )
