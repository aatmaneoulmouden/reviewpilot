"""Apply signed installation changes and queue PR reviews atomically."""

import logging

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.github.access import deactivate_selections, disconnect
from app.models import (
    ConnectionStatus, GitHubConnection, GitHubInstallationDelivery, GitHubRemovedRepository,
    MonitoredRepository, PullRequest, PullRequestStatus, Repository, Review, WebhookReviewDelivery,
)
from app.reviews.admission import check_pending
from app.reviews.quotas import check_retry_capacity
from app.reviews.queue import queue_review
from app.webhooks.schemas import InstallationChange, PullRequestWebhook


logger = logging.getLogger(__name__)


def duplicate_review(db: Session, repository_id: int, number: int, sha: str,
                     delivery_id: str) -> Review | None:
    delivery = db.get(WebhookReviewDelivery, delivery_id)
    if delivery is not None:
        return db.get(Review, delivery.review_id)
    original = db.scalar(select(Review).where(Review.github_delivery_id == delivery_id))
    if original is not None:
        return original
    return db.scalar(select(Review).join(PullRequest).join(Repository).where(
        Repository.github_repository_id == repository_id,
        PullRequest.number == number, Review.commit_sha == sha,
    ).order_by(Review.created_at, Review.id).limit(1))


def ingest_pull_request(db: Session, payload: PullRequestWebhook, delivery_id: str, *,
                        reconciled=False, dry_run=False, verify_snapshot=None) -> dict:
    metadata, incoming = payload.repository, payload.pull_request
    # Serialize PR creation/updates for this repository, including first delivery.
    repo = db.scalar(select(Repository).where(
        Repository.github_repository_id == metadata.id,
    ).with_for_update())
    owner = None if repo is None else db.scalar(select(GitHubConnection.installation_id).join(
        MonitoredRepository, MonitoredRepository.github_connection_id == GitHubConnection.id,
    ).where(
        GitHubConnection.user_id == MonitoredRepository.user_id,
        GitHubConnection.status == ConnectionStatus.CONNECTED,
        GitHubConnection.installation_id.is_not(None),
        GitHubConnection.encrypted_user_credentials.is_not(None),
        MonitoredRepository.repository_id == repo.id,
        MonitoredRepository.is_active.is_(True),
        *([GitHubConnection.installation_id == payload.installation.id] if payload.installation else []),
        ~select(GitHubRemovedRepository.repository_id).where(
            GitHubRemovedRepository.installation_id == GitHubConnection.installation_id,
            GitHubRemovedRepository.repository_id == metadata.id,
        ).exists(),
        ~select(GitHubInstallationDelivery.id).where(
            GitHubInstallationDelivery.installation_id == GitHubConnection.installation_id,
            GitHubInstallationDelivery.action == "deleted",
        ).exists(),
    ).order_by(GitHubConnection.installation_id).limit(1))
    if owner is None:
        db.rollback()
        return {"status": "ignored", "reason": "repository_not_monitored"}

    existing = duplicate_review(db, metadata.id, incoming.number, incoming.head.sha, delivery_id)
    if reconciled:
        if existing is not None:
            db.commit()
            return {"status": "ignored", "reason": "duplicate"}
        if not verify_snapshot():
            db.commit()
            return {"status": "ignored", "reason": "snapshot_changed"}
        if dry_run:
            db.commit()
            return {"status": "candidate"}
    pr = db.scalar(select(PullRequest).where(
        PullRequest.repository_id == repo.id, PullRequest.number == incoming.number,
    ))
    if existing is not None and (db.get(WebhookReviewDelivery, delivery_id) is not None
                                 or existing.github_delivery_id == delivery_id
                                 or pr is None or pr.head_sha != incoming.head.sha):
        # Redelivered old commits must not move the PR head backwards.
        if db.get(WebhookReviewDelivery, delivery_id) is None:
            db.add(WebhookReviewDelivery(id=delivery_id, review_id=existing.id))
        db.commit()
        logger.info("Duplicate webhook review_id=%s", existing.id)
        return {"status": "ignored", "reason": "duplicate", "review_id": str(existing.id)}

    try:
        if existing is None:
            check_pending(db, owner)
            if reconciled:
                check_retry_capacity(db, owner, include_all_pending=True)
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
        if existing is None:
            review.quota_installation_id = owner
            review.pinned_base_sha = incoming.base.sha
            review.reconciliation_source = reconciled
        if db.get(WebhookReviewDelivery, delivery_id) is None:
            db.add(WebhookReviewDelivery(id=delivery_id, review_id=review.id))
        db.commit()
    except IntegrityError:
        db.rollback()
        # Unique indexes remain the final guard if another writer races ingestion.
        existing = duplicate_review(db, metadata.id, incoming.number, incoming.head.sha, delivery_id)
        if existing is None:
            raise
        return {"status": "ignored", "reason": "duplicate", "review_id": str(existing.id)}
    if existing is not None:
        logger.info("Duplicate semantic review review_id=%s", review.id)
        return {"status": "ignored", "reason": "duplicate", "review_id": str(review.id)}
    return {"status": "accepted", "review_id": str(review.id)}


def apply_installation_change(db: Session, action: str, payload: InstallationChange, delivery_id: str) -> dict:
    installation_id = payload.installation.id
    try:
        with db.begin_nested():
            db.add(GitHubInstallationDelivery(id=delivery_id, installation_id=installation_id, action=action))
            db.flush()
    except IntegrityError:
        db.rollback()
        return {"status": "ignored", "reason": "duplicate"}

    connections = list(db.scalars(select(GitHubConnection).where(
        GitHubConnection.installation_id == installation_id,
    ).order_by(GitHubConnection.id).with_for_update().execution_options(populate_existing=True)))
    removed_ids = {repo.id for repo in payload.repositories_removed} if action == "removed" else set()
    added_ids = {repo.id for repo in payload.repositories_added} if action == "added" else set()
    for repository_id in sorted(removed_ids):
        if db.get(GitHubRemovedRepository, (installation_id, repository_id)) is None:
            try:
                with db.begin_nested():
                    db.add(GitHubRemovedRepository(installation_id=installation_id, repository_id=repository_id))
                    db.flush()
            except IntegrityError:
                # Another delivery recorded the same removal.
                pass
    if added_ids:
        db.execute(delete(GitHubRemovedRepository).where(
            GitHubRemovedRepository.installation_id == installation_id,
            GitHubRemovedRepository.repository_id.in_(added_ids),
        ))
    for connection in connections:
        if action == "deleted":
            if connection.status != ConnectionStatus.DISCONNECTED:
                disconnect(connection)
            deactivate_selections(db, connection)
        elif action == "suspend" and connection.status == ConnectionStatus.CONNECTED:
            connection.status = ConnectionStatus.SUSPENDED
        elif action == "unsuspend" and connection.status == ConnectionStatus.SUSPENDED:
            # Every subsequent grant still requires live installation and user access.
            connection.status = ConnectionStatus.CONNECTED
        elif removed_ids:
            db.execute(update(MonitoredRepository).where(
                MonitoredRepository.github_connection_id == connection.id,
                MonitoredRepository.user_id == connection.user_id,
                MonitoredRepository.repository_id.in_(select(Repository.id).where(
                    Repository.github_repository_id.in_(removed_ids),
                )),
            ).values(is_active=False))
    db.commit()
    return {"status": "accepted"}
