"""Apply signed installation changes and queue PR reviews atomically."""

import logging

from sqlalchemy import case, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.github.access import deactivate_selections, disconnect
from app.models import (
    ConnectionStatus, GitHubConnection, GitHubInstallationDelivery, GitHubRemovedRepository,
    MonitoredRepository, PullRequest, PullRequestStatus, Repository, Review, ReviewVersion, WebhookReviewDelivery,
)
from app.reviews.admission import check_pending
from app.reviews.quotas import check_retry_capacity
from app.reviews.queue import queue_review
from app.reviews.recovery import utc
from app.reviews.versions import ensure_version, lock_repository, select_current, snapshot_version
from app.webhooks.schemas import InstallationChange, PullRequestWebhook


logger = logging.getLogger(__name__)


def delivered_review(db, delivery_id):
    linked = select(WebhookReviewDelivery.review_id).where(WebhookReviewDelivery.id == delivery_id).scalar_subquery()
    return db.scalar(select(Review).where(
        or_(Review.id == linked, Review.github_delivery_id == delivery_id),
    ).limit(1))


def snapshot_attempt(db, pr_id, head, base):
    pinned = func.coalesce(Review.base_commit_sha, Review.pinned_base_sha,
                           Review.analysis_provenance["base_sha"].as_string())
    query = select(Review).where(Review.pull_request_id == pr_id, Review.commit_sha == head)
    if base is not None:
        # An unpinned old attempt might already have incurred a paid call.
        # Prefer an exact match if both kinds of attempt are present.
        query = query.where(or_(pinned == base, pinned.is_(None))).order_by(
            case((pinned == base, 0), else_=1))
    return db.scalar(query.order_by(Review.created_at, Review.id).limit(1))


def ingest_pull_request(db: Session, payload: PullRequestWebhook, delivery_id: str, *,
                        reconciled=False, dry_run=False, verify_snapshot=None) -> dict:
    metadata, incoming = payload.repository, payload.pull_request
    repository = select(Repository).where(Repository.github_repository_id == metadata.id)
    if db.get_bind().dialect.name == "sqlite":
        repo_id = db.scalar(repository.with_only_columns(Repository.id))
        if repo_id is not None:
            lock_repository(db, repo_id)
        repo = db.get(Repository, repo_id) if repo_id is not None else None
    else:
        repo = db.scalar(repository.with_for_update().execution_options(populate_existing=True))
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

    def ignored(reason, attempt=None, *, already_delivered=False):
        if attempt is not None and not already_delivered and not dry_run:
            db.add(WebhookReviewDelivery(id=delivery_id, review_id=attempt.id))
        db.commit()
        return ({"status": "ignored", "reason": reason, "review_id": str(attempt.id)} if attempt else
                {"status": "ignored", "reason": reason})

    # A delivered ID is never allowed to affect current selection on replay.
    if (delivered := delivered_review(db, delivery_id)) is not None:
        return ignored("duplicate", delivered, already_delivered=True)
    head, base = incoming.head.sha, incoming.base.sha
    pr = db.scalar(select(PullRequest).where(
        PullRequest.repository_id == repo.id, PullRequest.number == incoming.number,
    ).execution_options(populate_existing=True))
    existing = snapshot_attempt(db, pr.id, head, base) if pr else None
    version = snapshot_version(db, pr.id, head, base) if pr else None
    event_at = incoming.updated_at
    watermark = utc(pr.snapshot_event_at) if pr and pr.snapshot_event_at else None
    if base is None and (event_at is not None or (pr and (pr.snapshot_requires_live or
            db.scalar(select(ReviewVersion.id).where(ReviewVersion.pull_request_id == pr.id,
                                                    ReviewVersion.is_current.is_(True))) is not None))):
        # Older payloads may omit the base. They can acknowledge duplicate
        # deliveries but must not replace an explicitly pinned observation.
        return ignored("duplicate" if existing else "snapshot_unavailable", existing)
    if event_at is not None and watermark is not None and event_at < watermark:
        return ignored("duplicate" if existing else "snapshot_changed", existing)

    verified_live = False
    if reconciled:
        if existing is not None and version and version.is_current:
            db.commit()
            return {"status": "ignored", "reason": "duplicate"}
        # Even a previously admitted snapshot can become current again after
        # a force-push. Revalidate it under the admission lock before selection.
        if not verify_snapshot():
            return ignored("snapshot_changed")
        if dry_run:
            db.commit()
            return {"status": "ignored", "reason": "duplicate"} if existing else {"status": "candidate"}
        verified_live = True
    elif pr and not (version and version.is_current):
        if event_at is None and base is None and (watermark is not None or (existing and pr.head_sha != head)):
            return ignored("duplicate" if existing else "snapshot_changed", existing)
        if pr.snapshot_requires_live or (watermark is not None and event_at == watermark) or (
                event_at is None and base is not None):
            # A live manual observation has no event clock. Also, timestamps
            # only have second precision. Neither can be ordered by arrival.
            matches = (verify_snapshot() if verify_snapshot else
                       verify_webhook_snapshot(owner, metadata, incoming))
            if not matches:
                return ignored("duplicate" if existing else "snapshot_changed", existing)
            verified_live = True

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
        pr.head_sha = head
        if event_at is not None:
            pr.snapshot_event_at = event_at
        if verified_live:
            # A later delivery may carry a newer event time than this event
            # yet still precede what the live request observed.
            pr.snapshot_requires_live = True
        pr.status = (PullRequestStatus.MERGED if incoming.merged else
                     PullRequestStatus.OPEN if incoming.state == "open" else PullRequestStatus.CLOSED)
        pr.github_url = incoming.html_url
        db.flush()
        # A dedup match on an unknown legacy base cannot attest to that
        # attempt's version. Keep it unclassified without replaying paid work.
        version = ensure_version(db, pr.id, head, base) if existing is None else version
        if version is not None:
            select_current(db, version)
        else:
            db.execute(update(ReviewVersion).where(ReviewVersion.pull_request_id == pr.id,
                                                  ReviewVersion.is_current.is_(True)).values(is_current=False))
        review = existing if existing is not None else queue_review(
            db, pr, head, delivery_id, base=base, version_id=version.id if version else None)
        if existing is None:
            review.quota_installation_id = owner
            review.reconciliation_source = reconciled
        db.add(WebhookReviewDelivery(id=delivery_id, review_id=review.id))
        db.commit()
    except IntegrityError:
        db.rollback()
        # Unique indexes remain the final guard if another writer races ingestion.
        existing = delivered_review(db, delivery_id)
        if existing is None:
            pr_id = db.scalar(select(PullRequest.id).join(Repository).where(
                Repository.github_repository_id == metadata.id, PullRequest.number == incoming.number))
            existing = snapshot_attempt(db, pr_id, head, base) if pr_id else None
            if existing is None:
                raise
        return {"status": "ignored", "reason": "duplicate", "review_id": str(existing.id)}
    if existing is not None:
        logger.info("Duplicate semantic review review_id=%s", review.id)
        return {"status": "ignored", "reason": "duplicate", "review_id": str(review.id)}
    return {"status": "accepted", "review_id": str(review.id)}



def verify_webhook_snapshot(owner, metadata, incoming):
    from app.config import get_github_settings
    from app.github.service import GitHubError, GitHubService

    github = GitHubService(get_github_settings())
    try:
        token = github.snapshot_installation_token(owner, metadata.id)
        return github.retry_snapshot(token, metadata.full_name, metadata.id, incoming.number) == (
            incoming.head.sha, incoming.base.sha)
    except GitHubError as exc:
        if exc.health == "pr_not_open":
            return False
        raise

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
