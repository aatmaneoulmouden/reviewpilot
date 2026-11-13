"""Durable retention policy revisions and content-free security events."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class RetentionPolicy(Base):
    __tablename__ = "retention_policies"
    __table_args__ = (
        CheckConstraint("version > 0 AND duration_days BETWEEN 1 AND 36500", name="ck_retention_limits"),
        CheckConstraint("category = 'review_history' AND start_event = 'attempt_created'",
                        name="ck_retention_category"),
        CheckConstraint(
            "(status = 'draft' AND approved_by IS NULL AND approved_at IS NULL) OR "
            "(status IN ('approved', 'active') AND approved_by IS NOT NULL AND approved_at IS NOT NULL "
            "AND effective_at >= approved_at)", name="ck_retention_approval"),
    )

    repository_id: Mapped[UUID] = mapped_column(ForeignKey("repositories.id"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    category: Mapped[str] = mapped_column(String(24), default="review_history")
    start_event: Mapped[str] = mapped_column(String(24), default="attempt_created")
    duration_days: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(12))
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[UUID | None] = mapped_column(Uuid)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditEvent(Base):
    __tablename__ = "security_audit_events"
    __table_args__ = (
        Index("ix_security_audit_repository_page", "repository_id", "created_at", "id"),
        Index("ix_security_audit_installation_page", "installation_id", "created_at", "id"),
        Index("ix_security_audit_target", "target_id", "action", "created_at"),
        CheckConstraint("version = 1 AND actor_type IN ('user', 'system', 'github')",
                        name="ck_security_audit_actor"),
        CheckConstraint("outcome IN ('recorded', 'succeeded', 'failed', 'denied', 'blocked')",
                        name="ck_security_audit_outcome"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    version: Mapped[int] = mapped_column(Integer, server_default="1")
    event_type: Mapped[str] = mapped_column(String(24))
    actor_type: Mapped[str] = mapped_column(String(8))
    actor_id: Mapped[UUID | None] = mapped_column(Uuid)
    repository_id: Mapped[UUID | None] = mapped_column(Uuid)
    github_repository_id: Mapped[int | None] = mapped_column(BigInteger)
    installation_id: Mapped[int | None] = mapped_column(BigInteger)
    target_type: Mapped[str] = mapped_column(String(24))
    target_id: Mapped[UUID | None] = mapped_column(Uuid)
    action: Mapped[str] = mapped_column(String(32))
    outcome: Mapped[str] = mapped_column(String(12))
    reason: Mapped[str | None] = mapped_column(String(32))
    correlation_id: Mapped[UUID | None] = mapped_column(Uuid)
    related_event_id: Mapped[UUID | None] = mapped_column(Uuid, unique=True)
    policy_version: Mapped[int | None] = mapped_column(Integer)
    tool: Mapped[str | None] = mapped_column(String(24))
