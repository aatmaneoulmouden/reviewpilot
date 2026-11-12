"""Review runs, findings, and independent validation outcomes."""

from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Float, ForeignKey, ForeignKeyConstraint, Index, Integer, String, Text, UniqueConstraint, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.common import FindingSeverity, IdentityTimestamps, JSON_DATA, ReviewStatus, ValidationKind, ValidationStatus, enum_type

if TYPE_CHECKING:
    from app.models.repository import PullRequest
    from app.models.notification import EmailNotification


class ReviewVersion(IdentityTimestamps, Base):
    __tablename__ = "review_versions"
    __table_args__ = (
        UniqueConstraint("pull_request_id", "head_sha", "base_sha", name="uq_review_version_snapshot"),
        UniqueConstraint("pull_request_id", "id", name="uq_review_version_pr_id"),
        CheckConstraint("length(head_sha) = 40 AND length(base_sha) = 40", name="ck_review_version_shas"),
        Index("uq_review_version_current", "pull_request_id", unique=True,
              postgresql_where=text("is_current"), sqlite_where=text("is_current")),
        Index("ix_review_version_order", "pull_request_id", "created_at", "id"),
    )

    pull_request_id: Mapped[UUID] = mapped_column(ForeignKey("pull_requests.id"))
    head_sha: Mapped[str] = mapped_column(String(40))
    base_sha: Mapped[str] = mapped_column(String(40))
    is_current: Mapped[bool] = mapped_column(default=False, server_default=text("false"))


class Review(IdentityTimestamps, Base):
    __tablename__ = "reviews"
    __table_args__ = (
        Index("ix_review_recovery_due", "dispatch_after", "created_at",
              postgresql_where=text("status = 'Queued'"), sqlite_where=text("status = 'Queued'")),
        Index("ix_review_pending_owner", "quota_installation_id",
              postgresql_where=text("status IN ('Queued', 'Running')"),
              sqlite_where=text("status IN ('Queued', 'Running')")),
        CheckConstraint("length(commit_sha) = 40", name="ck_review_commit_sha_length"),
        Index("ix_review_pending_retry_owner", "quota_installation_id",
              postgresql_where=text("retry_of_review_id IS NOT NULL AND status IN ('Queued', 'Running')"),
              sqlite_where=text("retry_of_review_id IS NOT NULL AND status IN ('Queued', 'Running')")),
        Index("ix_review_pr_commit", "pull_request_id", "commit_sha"),
        UniqueConstraint("retry_of_review_id", name="uq_review_retry_parent"),
        CheckConstraint(
            "(retry_of_review_id IS NULL AND retry_connection_id IS NULL AND base_commit_sha IS NULL) OR "
            "(retry_of_review_id IS NOT NULL AND retry_of_review_id <> id AND retry_connection_id IS NOT NULL "
            "AND base_commit_sha IS NOT NULL AND length(base_commit_sha) = 40 AND github_delivery_id IS NULL "
            "AND quota_installation_id IS NOT NULL)", name="ck_review_retry_metadata",
        ),
        UniqueConstraint("github_delivery_id", name="uq_reviews_github_delivery_id"),
        ForeignKeyConstraint(["pull_request_id", "version_id"], ["review_versions.pull_request_id", "review_versions.id"],
                             name="fk_review_version_same_pr"),
        Index("ix_review_version_attempts", "version_id", "created_at", "id"),
        Index("ix_review_history_order", "created_at", "id"),
        Index("ix_review_pr_history", "pull_request_id", "created_at", "id"),
        Index("ix_review_history_status", "status", "created_at", "id"),
        Index("uq_review_webhook_pr_commit", "pull_request_id", "commit_sha",
              text("coalesce(pinned_base_sha, '')"), unique=True,
              postgresql_where=text("github_delivery_id IS NOT NULL"),
              sqlite_where=text("github_delivery_id IS NOT NULL")),
    )

    pull_request_id: Mapped[UUID] = mapped_column(ForeignKey("pull_requests.id"))
    version_id: Mapped[UUID | None] = mapped_column(Uuid)
    # Snapshot of the exact analyzed commit; never derived from the mutable PR head.
    # Multiple runs for the same commit are permitted for retries/reanalysis.
    commit_sha: Mapped[str] = mapped_column(String(40))
    # Null for explicit reruns; webhook-triggered runs have durable deduplication.
    github_delivery_id: Mapped[str | None] = mapped_column(String(255))
    retry_of_review_id: Mapped[UUID | None] = mapped_column(ForeignKey("reviews.id"))
    retry_connection_id: Mapped[UUID | None] = mapped_column(ForeignKey("github_connections.id"))
    base_commit_sha: Mapped[str | None] = mapped_column(String(40))
    quota_installation_id: Mapped[int | None] = mapped_column(BigInteger)
    dispatch_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[ReviewStatus] = mapped_column(enum_type(ReviewStatus, "review_status"), default=ReviewStatus.QUEUED, server_default="Queued", index=True)
    retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recovery: Mapped[dict[str, Any] | None] = mapped_column(JSON_DATA)
    claim_token: Mapped[str | None] = mapped_column(String(36))
    pinned_base_sha: Mapped[str | None] = mapped_column(String(40))
    reconciliation_source: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_message: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    # Null on historical placeholder completions; never backfilled from status.
    analysis_provenance: Mapped[dict[str, Any] | None] = mapped_column(JSON_DATA)
    error_code: Mapped[str | None] = mapped_column(String(32))
    # Atomic, versioned report owned by this review. Null for pre-REQ-006 data.
    validation_report: Mapped[dict[str, Any] | None] = mapped_column(JSON_DATA)

    pull_request: Mapped["PullRequest"] = relationship(back_populates="reviews")
    findings: Mapped[list["ReviewFinding"]] = relationship(back_populates="review")
    validation_results: Mapped[list["ValidationResult"]] = relationship(back_populates="review", foreign_keys="ValidationResult.review_id")
    email_notifications: Mapped[list["EmailNotification"]] = relationship(back_populates="review")


class ReconciliationCheckpoint(Base):
    __tablename__ = "review_reconciliation_checkpoint"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    repository_id: Mapped[UUID | None] = mapped_column(Uuid)
    pr_page: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    pr_offset: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_token: Mapped[str | None] = mapped_column(String(36))


class ReviewFinding(IdentityTimestamps, Base):
    __tablename__ = "review_findings"
    __table_args__ = (
        UniqueConstraint("review_id", "id", name="uq_finding_review_id"),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="ck_finding_confidence"),
        CheckConstraint("(start_line IS NULL AND end_line IS NULL) OR (start_line IS NOT NULL AND end_line IS NOT NULL AND start_line >= 1 AND end_line >= start_line)", name="ck_finding_line_range"),
        Index("ix_finding_review_severity", "review_id", "severity"),
        Index("ix_finding_review_category", "review_id", "category"),
    )

    review_id: Mapped[UUID] = mapped_column(ForeignKey("reviews.id"))
    category: Mapped[str] = mapped_column(String(100))
    severity: Mapped[FindingSeverity] = mapped_column(enum_type(FindingSeverity, "finding_severity"))
    file_path: Mapped[str | None] = mapped_column(Text)
    start_line: Mapped[int | None] = mapped_column(Integer)
    end_line: Mapped[int | None] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(Text)
    explanation: Mapped[str] = mapped_column(Text)
    recommended_action: Mapped[str] = mapped_column(Text)
    evidence: Mapped[str | None] = mapped_column(Text)
    impact: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Float)
    source_anchor: Mapped[str | None] = mapped_column(String(64))
    supporting_evidence: Mapped[dict[str, Any] | None] = mapped_column(JSON_DATA)

    review: Mapped["Review"] = relationship(back_populates="findings")
    validation_results: Mapped[list["ValidationResult"]] = relationship(back_populates="finding", foreign_keys="ValidationResult.finding_id")


class ValidationResult(IdentityTimestamps, Base):
    __tablename__ = "validation_results"
    __table_args__ = (
        ForeignKeyConstraint(["review_id", "finding_id"], ["review_findings.review_id", "review_findings.id"], name="fk_validation_finding_same_review"),
    )

    review_id: Mapped[UUID] = mapped_column(ForeignKey("reviews.id"), index=True)
    finding_id: Mapped[UUID | None] = mapped_column(index=True)
    kind: Mapped[ValidationKind] = mapped_column(enum_type(ValidationKind, "validation_kind"))
    status: Mapped[ValidationStatus] = mapped_column(enum_type(ValidationStatus, "validation_status"), default=ValidationStatus.PENDING, server_default="Pending")
    tool_name: Mapped[str | None] = mapped_column(String(255))
    output: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON_DATA)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    review: Mapped["Review"] = relationship(back_populates="validation_results", foreign_keys=[review_id])
    finding: Mapped["ReviewFinding | None"] = relationship(back_populates="validation_results", foreign_keys=[finding_id])


DECISION_CHECKS = (
    ("revision > 0", "ck_finding_decision_revision"),
    ("previous IN ('open','acknowledged','dismissed','escalated','resolved')", "ck_finding_decision_previous"),
    ("disposition IN ('open','acknowledged','dismissed','escalated','resolved') AND previous <> disposition",
     "ck_finding_decision_disposition"),
    ("action IN ('acknowledge','dismiss','escalate','resolve','reopen')", "ck_finding_decision_action"),
    ("action NOT IN ('dismiss','escalate','resolve') OR (rationale IS NOT NULL AND length(trim(rationale)) >= 8)",
     "ck_finding_decision_rationale"),
)


class FindingDecision(IdentityTimestamps, Base):
    __tablename__ = "finding_decisions"
    __table_args__ = (
        ForeignKeyConstraint(["review_id", "finding_id"], ["review_findings.review_id", "review_findings.id"],
                             name="fk_decision_finding_same_review"),
        UniqueConstraint("finding_id", "revision", name="uq_finding_decision_revision"),
        UniqueConstraint("finding_id", "request_id", name="uq_finding_decision_request"),
        Index("ix_finding_decision_review", "review_id"),
        *(CheckConstraint(expr, name=name) for expr, name in DECISION_CHECKS),
    )

    review_id: Mapped[UUID] = mapped_column(Uuid)
    finding_id: Mapped[UUID] = mapped_column(Uuid)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    revision: Mapped[int] = mapped_column(Integer)
    request_id: Mapped[UUID] = mapped_column(Uuid)
    action: Mapped[str] = mapped_column(String(16))
    previous: Mapped[str] = mapped_column(String(16))
    disposition: Mapped[str] = mapped_column(String(16))
    rationale: Mapped[str | None] = mapped_column(String(1000))
