"""Email delivery bookkeeping, independent from review processing status."""

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, Text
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
