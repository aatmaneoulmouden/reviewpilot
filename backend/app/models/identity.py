"""Application users and GitHub connection metadata and encrypted user credentials."""

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.common import ConnectionStatus, IdentityTimestamps, UserRole, enum_type

if TYPE_CHECKING:
    from app.models.repository import MonitoredRepository
    from app.models.notification import EmailNotification


class User(IdentityTimestamps, Base):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("auth_provider", "auth_subject", name="uq_user_auth_identity"),
        CheckConstraint(
            "(auth_provider IS NULL AND auth_subject IS NULL) OR "
            "(auth_provider IS NOT NULL AND auth_subject IS NOT NULL)",
            name="ck_user_auth_identity_pair",
        ),
    )

    email: Mapped[str] = mapped_column(String(320), unique=True)
    auth_provider: Mapped[str | None] = mapped_column(String(512))
    auth_subject: Mapped[str | None] = mapped_column(String(255))
    display_name: Mapped[str | None] = mapped_column(String(255))
    role: Mapped[UserRole] = mapped_column(enum_type(UserRole, "user_role"), default=UserRole.MEMBER, server_default="Member")

    github_connections: Mapped[list["GitHubConnection"]] = relationship(back_populates="user")
    monitored_repositories: Mapped[list["MonitoredRepository"]] = relationship(back_populates="user")
    email_notifications: Mapped[list["EmailNotification"]] = relationship(back_populates="user")


class GitHubConnection(IdentityTimestamps, Base):
    __tablename__ = "github_connections"
    __table_args__ = (UniqueConstraint("user_id", "github_user_id", name="uq_connection_user_github"),)

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    github_user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    github_login: Mapped[str] = mapped_column(String(255))
    installation_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    installation_account_login: Mapped[str | None] = mapped_column(String(255))
    installation_account_type: Mapped[str | None] = mapped_column(String(50))
    status: Mapped[ConnectionStatus] = mapped_column(enum_type(ConnectionStatus, "connection_status"), default=ConnectionStatus.CONNECTED, server_default="Connected")
    # An opaque reference to an external secret store, never a token value.
    credential_reference: Mapped[str | None] = mapped_column(String(512))
    encrypted_user_credentials: Mapped[str | None] = mapped_column(Text)
    credential_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    credential_rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    disconnected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped["User"] = relationship(back_populates="github_connections")
    monitored_repositories: Mapped[list["MonitoredRepository"]] = relationship(back_populates="github_connection")


class GitHubAuthorizationState(Base):
    """One short-lived, hashed callback nonce per local user; no GitHub tokens."""

    __tablename__ = "github_authorization_states"

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    state_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class GitHubInstallationDelivery(Base):
    """Receipt for an applied installation change."""

    __tablename__ = "github_installation_deliveries"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    installation_id: Mapped[int] = mapped_column(BigInteger, index=True)
    action: Mapped[str] = mapped_column(String(16))


class GitHubRemovedRepository(Base):
    """A signed removal blocks an installation/repository pair until re-added."""

    __tablename__ = "github_removed_repositories"

    installation_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    repository_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
