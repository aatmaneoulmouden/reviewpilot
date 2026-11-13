"""Prospective review retention with a durable logical-PR admission fence."""

from datetime import timedelta
from os import getenv
from typing import Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import String, delete, exists, func, or_, select, text, update
from sqlalchemy.orm import aliased

from app.governance.audit import Event, record
from app.models import (
    AuditEvent, EmailNotification, FindingDecision, PullRequest, RetentionPolicy, Review,
    ReviewEmail, ReviewFinding, ReviewStatus, ReviewVersion, User, UserRole, ValidationResult, WebhookReviewDelivery,
)
from app.reviews.queue import PURGED_DELIVERY_PREFIX
from app.reviews.recovery import utc
from app.reviews.versions import lock_repository

ACTIVE = (ReviewStatus.QUEUED, ReviewStatus.RUNNING)
MAX_BATCH = 25
MAX_ATTEMPTS_PER_PR = 250
DEPENDENTS = (FindingDecision, ValidationResult, ReviewFinding, EmailNotification, ReviewEmail)
EXTERNAL_VALIDATION = ("completed", "incomplete")


class PolicyRevision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    duration_days: int = Field(strict=True, ge=1, le=36500)
    effective_at: AwareDatetime
    status: Literal["draft", "approved", "active"]


def database_now(db):
    function = func.clock_timestamp if db.get_bind().dialect.name == "postgresql" else func.current_timestamp
    return utc(db.scalar(select(function())))


def latest_policy(db, repository_id):
    return db.scalar(select(RetentionPolicy).where(RetentionPolicy.repository_id == repository_id)
                     .order_by(RetentionPolicy.version.desc()).limit(1))


def require_operator(db, actor_id):
    role = db.scalar(select(User.role).where(User.id == actor_id).with_for_update())
    if role != UserRole.ADMIN:
        raise PermissionError("Governance changes require an operator administrator.")


def publish_policy(db, repository_id, actor_id, revision: PolicyRevision):
    """Stage a revision and audit record for a trusted operator, in one transaction."""
    require_operator(db, actor_id)
    lock_repository(db, repository_id)
    previous = latest_policy(db, repository_id)
    now = database_now(db)
    if revision.status != "active" and revision.effective_at < now:
        raise ValueError("The effective date must be prospective.")
    if revision.status != "draft":
        required = "draft" if revision.status == "approved" else "approved"
        if (previous is None or previous.status != required or previous.duration_days != revision.duration_days
                or utc(previous.effective_at) != revision.effective_at):
            raise ValueError("Approval and activation must preserve the preceding policy terms.")
    approved_by = approved_at = None
    if revision.status == "approved":
        approved_by, approved_at = actor_id, now
    elif revision.status == "active":
        approved_by, approved_at = previous.approved_by, previous.approved_at
    policy = RetentionPolicy(repository_id=repository_id, version=previous.version + 1 if previous else 1,
                             **revision.model_dump(), approved_by=approved_by, approved_at=approved_at)
    db.add(policy)
    record(db, Event.POLICY, actor_id=actor_id, repository_id=repository_id, target_id=repository_id,
           policy_version=policy.version, reason=policy.status)
    db.flush()
    return policy


def policy_status(policy, now):
    if policy is None:
        return "unconfigured"
    if policy.status == "active" and utc(policy.effective_at) > now:
        return "scheduled"
    return policy.status


def attempts_for(pr_id):
    return select(Review.id).where(Review.pull_request_id == pr_id).correlate_except(Review)


def external_validation(pr_id):
    """Require fresh operator evidence for attempts with external tool work."""
    evidence = aliased(AuditEvent)
    proof = select(func.max(evidence.created_at)).where(
        evidence.action == "external_cleanup_verified", evidence.target_id == pr_id,
    ).correlate_except(evidence).scalar_subquery()
    started = exists().where(
        AuditEvent.action == "tool_started",
        AuditEvent.target_id.in_(attempts_for(pr_id)),
        or_(proof.is_(None), AuditEvent.created_at >= proof),
    ).correlate_except(AuditEvent)
    stored_tool = exists().where(ValidationResult.review_id == Review.id, ValidationResult.tool_name.is_not(None))
    legacy = exists().where(
        Review.pull_request_id == pr_id,
        or_(Review.validation_report["status"].as_string().in_(EXTERNAL_VALIDATION), stored_tool),
        or_(proof.is_(None), Review.created_at >= proof),
    ).correlate_except(Review)
    return or_(started, legacy)


def lock_history(db, repository_id, pr_id):
    lock_repository(db, repository_id)
    pr = db.scalar(select(PullRequest).where(PullRequest.id == pr_id, PullRequest.repository_id == repository_id)
                   .with_for_update().execution_options(populate_existing=True))
    if pr is not None:
        # Serialize worker claims, recovery and FK inserts with lifecycle changes.
        db.execute(select(Review.id).where(Review.pull_request_id == pr_id).order_by(Review.id)
                   .limit(MAX_ATTEMPTS_PER_PR + 1).with_for_update()).all()
    return pr


def attest_external_cleanup(db, repository_id: UUID, pr_id: UUID, actor_id: UUID, evidence_id: UUID):
    """Record a trusted operator's verification after an external cleanup."""
    require_operator(db, actor_id)
    pr = lock_history(db, repository_id, pr_id)
    if pr is None or pr.reviews_purged_at or db.scalar(exists().where(
            Review.pull_request_id == pr.id, Review.status.in_(ACTIVE)).select()):
        raise ValueError("External cleanup cannot be confirmed for this pull request.")
    if db.scalar(select(external_validation(pr.id))):
        record(db, Event.EXTERNAL_CLEANUP, actor_id=actor_id, repository_id=repository_id,
               target_id=pr.id, correlation_id=evidence_id)


def set_retention_hold(db, repository_id: UUID, pr_id: UUID, actor_id: UUID, *, held: bool):
    require_operator(db, actor_id)
    lock_repository(db, repository_id)
    pr = db.scalar(select(PullRequest).where(PullRequest.id == pr_id, PullRequest.repository_id == repository_id)
                   .with_for_update().execution_options(populate_existing=True))
    if pr is None or pr.reviews_purged_at:
        raise ValueError("A retention hold is unavailable for this pull request.")
    if pr.review_retention_hold != held:
        pr.review_retention_hold = held
        record(db, Event.RETENTION_HOLD, actor_id=actor_id, repository_id=repository_id,
               target_id=pr.id, reason="hold_set" if held else "hold_released")


def cross_pr_references(pr_id):
    attempts = attempts_for(pr_id)
    return exists().where(
        Review.pull_request_id != pr_id,
        or_(Review.retry_of_review_id.in_(attempts),
            Review.recovery["dead_letter"]["recovery_review_id"].as_string().in_(
                select(Review.id.cast(String)).where(Review.pull_request_id == pr_id))),
    )


def eligibility(db, pr, policy, now, *, hypothetical=None):
    if pr.reviews_purged_at:
        return "already_deleted"
    if pr.review_retention_hold:
        return "on_hold"
    oldest, newest = db.execute(select(func.min(Review.created_at), func.max(Review.created_at))
                               .where(Review.pull_request_id == pr.id)).one()
    if oldest is None:
        return "no_reviews"
    if db.scalar(select(exists(attempts_for(pr.id).offset(MAX_ATTEMPTS_PER_PR)))):
        return "scope_too_large"
    if db.scalar(exists().where(Review.pull_request_id == pr.id, Review.status.in_(ACTIVE)).select()):
        return "active_work"
    if db.scalar(select(external_validation(pr.id))):
        return "external_cleanup_unverified"
    if db.scalar(select(cross_pr_references(pr.id))):
        return "linked_history"
    if hypothetical is not None:
        return "hypothetically_eligible" if utc(newest) <= now - timedelta(days=hypothetical) else "too_recent"
    state = policy_status(policy, now)
    if state != "active":
        return f"policy_{state}"
    if utc(oldest) < utc(policy.effective_at):
        return "outside_effective_scope"
    if utc(newest) > now - timedelta(days=policy.duration_days):
        return "too_recent"
    return "eligible"


def preview(db, pr, policy, *, hypothetical=None):
    attempts = attempts_for(pr.id)
    counts = {
        model.__tablename__: db.scalar(select(func.count()).select_from(model).where(model.review_id.in_(attempts)))
        for model in DEPENDENTS
    }
    counts["reviews"] = db.scalar(select(func.count()).select_from(Review).where(Review.pull_request_id == pr.id))
    counts["review_versions"] = db.scalar(select(func.count()).select_from(ReviewVersion)
                                         .where(ReviewVersion.pull_request_id == pr.id))
    return {"pull_request_number": pr.number, "record_counts": counts,
            "eligibility": eligibility(db, pr, policy, database_now(db), hypothetical=hypothetical),
            "retained": ["PR metadata", "Security audit events", "Paid-attempt ledger and delivery fingerprints"],
            "external": ["Downloaded exports", "Provider copies, backups and logs"]}


def execution_enabled():
    return getenv("REVIEW_RETENTION_MODE") == "execute"


def delete_history(db, repository_id, pr_id):
    """Recheck and purge one PR in the caller's transaction."""
    if not execution_enabled() or db.get_bind().dialect.name != "postgresql":
        return "execution_disabled"
    db.execute(text("SET LOCAL lock_timeout = '2s'"))
    db.execute(text("SET LOCAL statement_timeout = '15s'"))
    pr = lock_history(db, repository_id, pr_id)
    if pr is None:
        return "missing"
    policy = latest_policy(db, repository_id)
    now = database_now(db)
    status = eligibility(db, pr, policy, now)
    if status != "eligible":
        return status
    correlation = uuid4()
    record(db, Event.DELETE_REQUESTED, repository_id=repository_id, target_id=pr_id,
           correlation_id=correlation, policy_version=policy.version)
    pr.reviews_purged_at = now
    db.flush()  # The disposition DELETE trigger verifies both the fence and request in this transaction.
    receipt = WebhookReviewDelivery
    # Preserve replay detection without keeping raw delivery keys, including
    # reconciliation keys that embed commit SHAs and PR numbers.
    fingerprint = func.encode(func.sha256(func.convert_to(receipt.id, "UTF8")), "hex")
    db.execute(update(receipt).where(receipt.review_id.in_(attempts_for(pr_id)))
               .values(id=func.concat(PURGED_DELIVERY_PREFIX, fingerprint))
               .execution_options(synchronize_session=False))
    for model in DEPENDENTS:
        db.execute(delete(model).where(model.review_id.in_(attempts_for(pr_id))))
    db.execute(delete(Review).where(Review.pull_request_id == pr_id))
    db.execute(delete(ReviewVersion).where(ReviewVersion.pull_request_id == pr_id))
    record(db, Event.DELETED, repository_id=repository_id, target_id=pr_id, correlation_id=correlation,
           policy_version=policy.version)
    return "deleted"


def candidates(db, limit):
    """Bound the batch after filtering by current policy, age, holds and work."""
    policy = RetentionPolicy
    pr = PullRequest
    review = Review

    newer = aliased(policy)
    now = database_now(db)
    if db.get_bind().dialect.name == "postgresql":
        cutoff = now - func.make_interval(0, 0, 0, policy.duration_days)
    else:
        cutoff = func.datetime(now, func.printf("-%d days", policy.duration_days))
    excluded = exists().where(
        review.pull_request_id == pr.id,
        or_(review.created_at < policy.effective_at, review.created_at > cutoff, review.status.in_(ACTIVE)),
    ).correlate(pr, policy)
    recent_failure = exists().where(
        AuditEvent.target_id == pr.id, AuditEvent.action == "deletion_failed",
        AuditEvent.created_at > now - timedelta(hours=1),
    )
    return db.execute(select(pr.repository_id, pr.id).join(policy, policy.repository_id == pr.repository_id)
                      .where(policy.status == "active", policy.effective_at <= now,
                             ~exists().where(newer.repository_id == policy.repository_id, newer.version > policy.version),
                             pr.reviews_purged_at.is_(None), pr.review_retention_hold.is_(False),
                             exists(attempts_for(pr.id)), ~exists(attempts_for(pr.id).offset(MAX_ATTEMPTS_PER_PR)),
                             ~excluded, ~external_validation(pr.id),
                             ~cross_pr_references(pr.id), ~recent_failure)
                      .order_by(pr.repository_id, pr.id).limit(min(max(limit, 1), MAX_BATCH))).all()


def run_retention(db, *, limit=MAX_BATCH):
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SET LOCAL statement_timeout = '15s'"))
    rows = candidates(db, limit)
    db.rollback()
    summary = {"candidates": len(rows), "deleted": 0, "failed": 0, "skipped": 0}
    if not execution_enabled():
        return summary
    for repository_id, pr_id in rows:
        try:
            status = delete_history(db, repository_id, pr_id)
            db.commit()
        except Exception:
            db.rollback()
            record(db, Event.DELETE_FAILED, repository_id=repository_id, target_id=pr_id,
                   outcome="failed", reason="execution_error")
            db.commit()
            summary["failed"] += 1
        else:
            summary["deleted" if status == "deleted" else "skipped"] += 1
    return summary
