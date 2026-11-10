"""Durable installation quota serialization and conservative paid attempts."""
from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String, Index
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class AIQuotaOwner(Base):
    __tablename__ = "ai_quota_owners"
    installation_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # A no-op UPDATE acquires a write lock on PostgreSQL and offline SQLite.
    lock_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class AIReviewAttempt(Base):
    __tablename__ = "ai_review_attempts"
    __table_args__ = (
        Index("ix_ai_attempt_owner_time", "installation_id", "attempted_at"),
        Index("ix_ai_attempt_owner_lease", "installation_id", "expires_at"),
    )
    review_id: Mapped[UUID] = mapped_column(ForeignKey("reviews.id"), primary_key=True)
    installation_id: Mapped[int] = mapped_column(ForeignKey("ai_quota_owners.installation_id"))
    attempted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WebhookReviewDelivery(Base):
    __tablename__ = "webhook_review_deliveries"
    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    review_id: Mapped[UUID] = mapped_column(ForeignKey("reviews.id"), index=True)
