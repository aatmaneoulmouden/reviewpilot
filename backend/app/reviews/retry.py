"""Authorize and stage a manual attempt in the same transaction as admission."""

from collections.abc import Callable
from uuid import UUID
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.github.access import accessible_repositories, active_connections, selected_repositories, user_token
from app.github.service import GitHubError, GitHubService
from app.models import PullRequest, Repository, Review, ReviewStatus
from app.repositories.policy import evaluate, subscriptions
from app.reviews.admission import check_pending
from app.reviews.quotas import check_retry_capacity
from app.reviews.results import ERRORS, ReviewProcessingError
from app.reviews.versions import ensure_version, lock_repository, select_current


def unavailable_review() -> HTTPException:
    return HTTPException(404, "Review unavailable. Check your GitHub connection and repository access.")


def stage_retry(db: Session, user_id: UUID, review_id: UUID,
                service_factory: Callable[[], GitHubService]) -> tuple[Review, bool]:
    row = db.execute(select(Review, PullRequest, Repository).join(
        PullRequest, Review.pull_request_id == PullRequest.id,
    ).join(Repository, PullRequest.repository_id == Repository.id).where(
        Review.id == review_id,
    )).one_or_none()
    if row is None:
        raise unavailable_review()
    source, pr, repo = row
    github_id = repo.github_repository_id
    for connection in active_connections(db, user_id=user_id):
        if not selected_repositories(db, connection, repo.id):
            continue
        try:
            service = service_factory()
            token = user_token(db, service, connection)
            metadata = accessible_repositories(db, service, connection, {github_id}, token).get(github_id)
        except GitHubError as exc:
            if exc.status_code in (403, 404):
                continue
            raise HTTPException(503, "GitHub repository authorization is temporarily unavailable.") from None
        if metadata and not (metadata.archived or metadata.disabled):
            break
    else:
        raise unavailable_review()

    if source.status in (ReviewStatus.QUEUED, ReviewStatus.RUNNING):
        raise HTTPException(409, "A review is already queued or processing for this pull request.")
    if source.status != ReviewStatus.FAILED:
        raise HTTPException(409, "Only failed reviews can be retried.")

    # Replays use the already admitted snapshot. Re-publishing a queued
    # child still requires current policy eligibility; settled children are read-only.
    child = select(Review).where(Review.retry_of_review_id == source.id)
    lock_repository(db, repo.id)
    db.refresh(pr)
    if pr.reviews_purged_at is not None or db.get(Review, review_id, populate_existing=True) is None:
        raise unavailable_review()
    existing = db.scalar(child)
    if existing is not None and existing.status != ReviewStatus.QUEUED:
        return existing, False
    try:
        policy = subscriptions(db, repo.id, [connection]).get(connection.id)
        if policy is None:
            raise unavailable_review()
        expected = (existing.commit_sha, existing.base_commit_sha) if existing is not None else None
        reason, snapshot = evaluate(policy, service, token, metadata.full_name, github_id, pr.number,
                                    expected=expected)
        if reason is not None:
            raise HTTPException(409, "This pull request does not match your current monitoring settings.")
        if existing is not None:
            return existing, False
        head, base = snapshot[:2] if snapshot else service.retry_snapshot(
            token, metadata.full_name, github_id, pr.number)
    except GitHubError as exc:
        if exc.health in {"snapshot_changed", "context_limit", "invalid_response"}:
            raise HTTPException(409, "The current pull request could not be verified for monitoring.") from None
        if exc.health == "pr_not_open":
            raise HTTPException(409, "The pull request is closed or merged.") from None
        if exc.status_code in (403, 404):
            raise HTTPException(404, "The pull request is unavailable. Check your GitHub access.") from None
        raise HTTPException(503, "GitHub pull request state is temporarily unavailable.") from None

    pinned = func.coalesce(Review.base_commit_sha, Review.pinned_base_sha,
                           Review.analysis_provenance["base_sha"].as_string())
    statuses = set(db.scalars(select(Review.status).where(
        Review.pull_request_id == pr.id, Review.commit_sha == head,
        or_(pinned == base, pinned.is_(None)),
        Review.status.in_((ReviewStatus.QUEUED, ReviewStatus.RUNNING, ReviewStatus.COMPLETED, ReviewStatus.PARTIAL)),
    ).distinct()))
    if statuses & {ReviewStatus.QUEUED, ReviewStatus.RUNNING}:
        raise HTTPException(409, "A review is already queued or processing for the current commit.")
    if statuses & {ReviewStatus.COMPLETED, ReviewStatus.PARTIAL}:
        raise HTTPException(409, "The current commit already has a completed review.")
    try:
        check_pending(db, connection.installation_id)
        check_retry_capacity(db, connection.installation_id)
    except ValueError:
        raise HTTPException(503, "Review admission is temporarily unavailable.") from None
    except ReviewProcessingError as exc:
        if exc.code in ("quota", "concurrency"):
            raise HTTPException(429, ERRORS[exc.code]) from None
        raise HTTPException(503, "Review admission is temporarily unavailable.") from None

    version = ensure_version(db, pr.id, head, base)
    if not version.is_current:
        # This is a live snapshot change, not a consequence of retry execution.
        select_current(db, version)
        pr.head_sha = head
        pr.snapshot_requires_live = True
    review = Review(pull_request_id=pr.id, version_id=version.id, commit_sha=head, base_commit_sha=base,
                    retry_of_review_id=source.id, retry_connection_id=connection.id,
                    quota_installation_id=connection.installation_id, status=ReviewStatus.QUEUED)
    db.add(review)
    db.flush()
    data = dict(source.recovery or {})
    if dead := data.get("dead_letter"):
        data["dead_letter"] = {**dead, "disposition": "manual_retry_admitted",
                               "resolved_at": datetime.now(timezone.utc).isoformat(),
                               "recovery_actor_id": str(user_id), "recovery_review_id": str(review.id)}
        source.recovery = data
    return review, True
