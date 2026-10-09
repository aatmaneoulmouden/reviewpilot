"""Atomic ingestion without GitHub API calls or review processing."""

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import MonitoredRepository, PullRequest, PullRequestStatus, Repository, Review
from app.reviews.queue import queue_review
from app.webhooks.schemas import PullRequestWebhook


def duplicate_review(db: Session, repository_id: int, number: int, sha: str,
                     delivery_id: str) -> Review | None:
    return db.scalar(select(Review).join(PullRequest).join(Repository).where(or_(
        Review.github_delivery_id == delivery_id,
        (Repository.github_repository_id == repository_id)
        & (PullRequest.number == number) & (Review.commit_sha == sha),
    )))


def ingest_pull_request(db: Session, payload: PullRequestWebhook, delivery_id: str) -> dict:
    metadata, incoming = payload.repository, payload.pull_request
    # Serialize PR creation/updates for this repository, including first delivery.
    repo = db.scalar(select(Repository).where(
        Repository.github_repository_id == metadata.id,
    ).with_for_update())
    if repo is None or db.scalar(select(MonitoredRepository.id).where(
        MonitoredRepository.repository_id == repo.id,
        MonitoredRepository.is_active.is_(True),
    ).limit(1)) is None:
        db.rollback()
        return {"status": "ignored", "reason": "repository_not_monitored"}

    existing = duplicate_review(db, metadata.id, incoming.number, incoming.head.sha, delivery_id)
    pr = db.scalar(select(PullRequest).where(
        PullRequest.repository_id == repo.id, PullRequest.number == incoming.number,
    ))
    if existing is not None and (existing.github_delivery_id == delivery_id
                                 or pr is None or pr.head_sha != incoming.head.sha):
        # Redelivered old commits must not move the PR head backwards.
        db.rollback()
        return {"status": "ignored", "reason": "duplicate", "review_id": str(existing.id)}

    try:
        repo.owner_login = metadata.owner.login
        repo.name = metadata.name
        repo.full_name = metadata.full_name
        repo.github_url = metadata.html_url
        repo.default_branch = metadata.default_branch
        repo.language = metadata.language
        repo.is_private = metadata.private
        repo.is_archived = metadata.archived
        if pr is None:
            pr = PullRequest(repository_id=repo.id, number=incoming.number)
            db.add(pr)
        pr.title = incoming.title
        pr.base_branch = incoming.base.ref
        pr.head_branch = incoming.head.ref
        pr.head_sha = incoming.head.sha
        pr.status = (PullRequestStatus.MERGED if incoming.merged else
                     PullRequestStatus.OPEN if incoming.state == "open" else PullRequestStatus.CLOSED)
        pr.github_url = incoming.html_url
        db.flush()
        review = existing if existing is not None else queue_review(db, pr, incoming.head.sha, delivery_id)
        db.commit()
    except IntegrityError:
        db.rollback()
        # Unique indexes remain the final guard if another writer races ingestion.
        existing = duplicate_review(db, metadata.id, incoming.number, incoming.head.sha, delivery_id)
        if existing is None:
            raise
        return {"status": "ignored", "reason": "duplicate", "review_id": str(existing.id)}
    if existing is not None:
        return {"status": "ignored", "reason": "duplicate", "review_id": str(review.id)}
    return {"status": "accepted", "review_id": str(review.id)}
