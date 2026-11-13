"""Repositories, monitoring subscriptions, PRs, and commit-specific code chunks."""

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.common import IdentityTimestamps, JSON_DATA, PullRequestStatus, enum_type

if TYPE_CHECKING:
    from app.models.identity import GitHubConnection, User
    from app.models.review import Review


class Repository(IdentityTimestamps, Base):
    __tablename__ = "repositories"

    github_repository_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    owner_login: Mapped[str] = mapped_column(String(255), index=True)
    name: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(512), unique=True)
    github_url: Mapped[str] = mapped_column(Text)
    default_branch: Mapped[str | None] = mapped_column(String(255))
    language: Mapped[str | None] = mapped_column(String(100))
    is_private: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")

    monitored_repositories: Mapped[list["MonitoredRepository"]] = relationship(back_populates="repository")
    pull_requests: Mapped[list["PullRequest"]] = relationship(back_populates="repository")
    chunks: Mapped[list["RepositoryChunk"]] = relationship(back_populates="repository")


class MonitoredRepository(IdentityTimestamps, Base):
    __tablename__ = "monitored_repositories"
    __table_args__ = (
        UniqueConstraint("user_id", "repository_id", name="uq_monitored_user_repository"),
        CheckConstraint("branch_rules IS NULL OR CASE WHEN jsonb_typeof(branch_rules) = 'array' "
                        "THEN jsonb_array_length(branch_rules) BETWEEN 1 AND 32 "
                        "AND octet_length(branch_rules::text) <= 40000 ELSE false END",
                        name="ck_monitored_branch_rules_size").ddl_if(dialect="postgresql"),
        CheckConstraint("language_rules IS NULL OR CASE WHEN jsonb_typeof(language_rules) = 'array' "
                        "THEN jsonb_array_length(language_rules) BETWEEN 1 AND 5 "
                        "AND octet_length(language_rules::text) <= 256 ELSE false END",
                        name="ck_monitored_language_rules_size").ddl_if(dialect="postgresql"),
    )

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), index=True)
    repository_id: Mapped[UUID] = mapped_column(ForeignKey("repositories.id"), index=True)
    github_connection_id: Mapped[UUID | None] = mapped_column(ForeignKey("github_connections.id"), index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")

    policy_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    branch_rules: Mapped[list[str] | None] = mapped_column(JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql"))
    language_rules: Mapped[list[str] | None] = mapped_column(
        JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql"))
    policy_revision: Mapped[UUID | None] = mapped_column()

    user: Mapped["User"] = relationship(back_populates="monitored_repositories")
    repository: Mapped["Repository"] = relationship(back_populates="monitored_repositories")
    github_connection: Mapped["GitHubConnection | None"] = relationship(back_populates="monitored_repositories")


class PullRequest(IdentityTimestamps, Base):
    __tablename__ = "pull_requests"
    reviews_purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_retention_hold: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    __table_args__ = (
        UniqueConstraint("repository_id", "number", name="uq_pr_repository_number"),
        CheckConstraint("number > 0", name="ck_pr_positive_number"),
        CheckConstraint("length(head_sha) = 40", name="ck_pr_head_sha_length"),
        Index("ix_pr_repository_status", "repository_id", "status"),
    )

    repository_id: Mapped[UUID] = mapped_column(ForeignKey("repositories.id"))
    number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str | None] = mapped_column(Text)
    base_branch: Mapped[str] = mapped_column(String(255))
    head_branch: Mapped[str] = mapped_column(String(255))
    head_sha: Mapped[str] = mapped_column(String(40))
    snapshot_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    snapshot_requires_live: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    status: Mapped[PullRequestStatus] = mapped_column(enum_type(PullRequestStatus, "pull_request_status"), default=PullRequestStatus.OPEN, server_default="Open")
    github_url: Mapped[str] = mapped_column(Text)

    repository: Mapped["Repository"] = relationship(back_populates="pull_requests")
    reviews: Mapped[list["Review"]] = relationship(back_populates="pull_request")


class RepositoryChunk(IdentityTimestamps, Base):
    __tablename__ = "repository_chunks"
    __table_args__ = (
        UniqueConstraint("repository_id", "commit_sha", "file_path", "chunk_index", name="uq_chunk_repository_commit_path_index"),
        CheckConstraint("length(commit_sha) = 40", name="ck_chunk_commit_sha_length"),
        CheckConstraint("chunk_index >= 0", name="ck_chunk_index_nonnegative"),
        CheckConstraint("start_line >= 1 AND end_line >= start_line", name="ck_chunk_line_range"),
        Index("ix_chunk_repository_commit", "repository_id", "commit_sha"),
    )

    repository_id: Mapped[UUID] = mapped_column(ForeignKey("repositories.id"))
    file_path: Mapped[str] = mapped_column(Text)
    commit_sha: Mapped[str] = mapped_column(String(40))
    language: Mapped[str | None] = mapped_column(String(100))
    chunk_index: Mapped[int] = mapped_column(Integer)
    start_line: Mapped[int] = mapped_column(Integer)
    end_line: Mapped[int] = mapped_column(Integer)
    chunk_text: Mapped[str] = mapped_column(Text)
    # Nullable numeric JSON array until a future migration introduces pgvector.
    embedding: Mapped[list[float] | None] = mapped_column(JSON_DATA)
    embedding_model: Mapped[str | None] = mapped_column(String(255))

    repository: Mapped["Repository"] = relationship(back_populates="chunks")
