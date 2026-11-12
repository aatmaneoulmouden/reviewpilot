"""Shared model types and timestamps."""

from datetime import datetime
from enum import Enum
from uuid import UUID, uuid4

from sqlalchemy import DateTime, Enum as SAEnum, JSON, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

JSON_DATA = JSON().with_variant(JSONB(), "postgresql")


def enum_type(enum_class: type[Enum], name: str) -> SAEnum:
    return SAEnum(enum_class, name=name, native_enum=False, create_constraint=True,
                  validate_strings=True, values_callable=lambda cls: [e.value for e in cls])


class IdentityTimestamps:
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class UserRole(str, Enum):
    MEMBER = "Member"
    ADMIN = "Admin"


class ConnectionStatus(str, Enum):
    CONNECTED = "Connected"
    DISCONNECTED = "Disconnected"
    SUSPENDED = "Suspended"


class PullRequestStatus(str, Enum):
    OPEN = "Open"
    CLOSED = "Closed"
    MERGED = "Merged"


class ReviewStatus(str, Enum):
    PARTIAL = "Partial"
    QUEUED = "Queued"
    RUNNING = "Running"
    COMPLETED = "Completed"
    FAILED = "Failed"


class FindingSeverity(str, Enum):
    HIGH = "High"
    MEDIUM = "Medium"
    LOW = "Low"


class ValidationKind(str, Enum):
    TEST = "Test"
    LINT = "Lint"
    SECURITY = "Security"


class ValidationStatus(str, Enum):
    PENDING = "Pending"
    RUNNING = "Running"
    PASSED = "Passed"
    FAILED = "Failed"
    ERROR = "Error"
    SKIPPED = "Skipped"


class NotificationStatus(str, Enum):
    PENDING = "Pending"
    SENT = "Sent"
    FAILED = "Failed"
