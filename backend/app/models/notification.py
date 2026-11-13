"""Email delivery bookkeeping, independent from review processing status."""

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text,
                        UniqueConstraint, false, func, true)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.common import IdentityTimestamps, NotificationStatus, enum_type

if TYPE_CHECKING:
    from app.models.identity import User
    from app.models.review import Review


class EmailNotification(IdentityTimestamps, Base):
    __tablename__ = "email_notifications"
    __table_args__ = (CheckConstraint("attempt_count >= 0", name="ck_notification_attempts"),)

    review_id: Mapped[UUID] = mapped_column(ForeignKey("reviews.id"), index=True)
    user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"), index=True)
    recipient_email: Mapped[str] = mapped_column(String(320))
    status: Mapped[NotificationStatus] = mapped_column(enum_type(NotificationStatus, "notification_status"), default=NotificationStatus.PENDING, server_default="Pending", index=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_message: Mapped[str | None] = mapped_column(Text)
    provider_message_id: Mapped[str | None] = mapped_column(String(255))

    review: Mapped["Review"] = relationship(back_populates="email_notifications")
    user: Mapped["User | None"] = relationship(back_populates="email_notifications")


class NotificationPreference(Base):
    __tablename__ = "notification_preferences"
    __table_args__ = (CheckConstraint("revision > 0", name="ck_notification_preference_revision"),)

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    completed: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    partial: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    failed: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    revision: Mapped[int] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ReviewEmail(IdentityTimestamps, Base):
    """One email intent per attempt, outcome and recipient. The ID is the delivery key."""

    __tablename__ = "review_email_outbox"
    __table_args__ = (
        UniqueConstraint("review_id", "event", "user_id", name="uq_review_email_event_recipient"),
        CheckConstraint("event IN ('completed', 'partial', 'failed')", name="ck_review_email_event"),
        CheckConstraint("state IN ('pending', 'sending', 'accepted', 'suppressed', 'failed', 'ambiguous')",
                        name="ck_review_email_state"),
        CheckConstraint("attempt_count >= 0", name="ck_review_email_attempts"),
        Index("ix_review_email_due", "state", "next_attempt_at", "id"),
        Index("ix_review_email_user", "user_id"),
    )

    review_id: Mapped[UUID] = mapped_column(ForeignKey("reviews.id", ondelete="CASCADE"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    event: Mapped[str] = mapped_column(String(12))
    state: Mapped[str] = mapped_column(String(12), default="pending", server_default="pending")
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dispatch_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider: Mapped[str | None] = mapped_column(String(12))
    provider_message_id: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(String(32))
    payload_digest: Mapped[str | None] = mapped_column(String(64))
    possibly_accepted: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
