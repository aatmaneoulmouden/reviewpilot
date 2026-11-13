"""Apply signed installation changes and queue PR reviews atomically."""

import logging
from time import monotonic

from fastapi import HTTPException
from sqlalchemy import case, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.github import routes as github_routes
from app.governance.audit import Event, delivery_reference, record
from app.github.access import accessible_repositories, active_connections, deactivate_selections, disconnect, user_token
from app.github.service import GitHubError
from app.models import (
    ConnectionStatus, GitHubConnection, GitHubInstallationDelivery, GitHubRemovedRepository,
    MonitoredRepository, PullRequest, PullRequestStatus, Repository, Review, ReviewVersion, WebhookReviewDelivery,
)
from app.repositories.policy import evaluate, subscriptions
from app.reviews.admission import check_pending
from app.reviews.quotas import check_retry_capacity
from app.reviews.queue import purged_delivery_key, queue_review
from app.reviews.recovery import utc
from app.reviews.versions import ensure_version, lock_repository, select_current, snapshot_version
from app.webhooks.schemas import InstallationChange, PullRequestWebhook


logger = logging.getLogger(__name__)


def delivered_review(db, delivery_id):
    linked = select(WebhookReviewDelivery.review_id).where(WebhookReviewDelivery.id == delivery_id).scalar_subquery()
    return db.scalar(select(Review).where(
        or_(Review.id == linked, Review.github_delivery_id == delivery_id),
    ).limit(1))


def delivery_was_recorded(db, delivery_id):
    keys = (delivery_id, purged_delivery_key(delivery_id))
    return db.scalar(select(WebhookReviewDelivery.id).where(WebhookReviewDelivery.id.in_(keys)).limit(1)) is not None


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


def eligible_subscription(db, repo, incoming, connections, policies, github=None, *, reconciled=False, verified_grant=None):
    # Check unrestricted subscriptions first; this can avoid fetching any files.
    eligible = sorted((c for c in connections if c.id in policies), key=lambda c: (
        policies[c.id].language_rules is not None, policies[c.id].branch_rules is not None,
        c.installation_id, c.id,
    ))
    if not eligible:
        return None, "repository_not_monitored", None
    cache = {}
    reasons = {}
    transient = None
    for connection in eligible:
        policy = policies[connection.id]
        if not policy.policy_enabled:
            reasons["monitoring_disabled"] = None
            continue
        phase = "authorization"
        try:
            if github is None:
                github = github_routes.get_github_service()
                github.request_budget = 40
                github.request_deadline = monotonic() + 12
            if verified_grant is not None and connection.id == verified_grant[0]:
                metadata, token = verified_grant[2:]
            else:
                token = user_token(db, github, connection)
                metadata = accessible_repositories(db, github, connection, {repo.github_repository_id}, token).get(
                    repo.github_repository_id)
            if metadata is None or metadata.archived or metadata.disabled:
                reasons["no_authorized_matching_subscription"] = None
                continue
            phase = "metadata"
            reason, snapshot = evaluate(policy, github, token, metadata.full_name, repo.github_repository_id,
                                        incoming.number, expected=(incoming.head.sha, incoming.base.sha), cache=cache)
            if reason is None:
                return connection.installation_id, None, snapshot
            reasons[reason] = snapshot
        except GitHubError as exc:
            if exc.status_code == 503 or (exc.status_code >= 500 and
                    exc.health not in {"context_limit", "invalid_credentials", "invalid_response"}):
                transient = (exc, phase)
                if exc.health in {"scan_budget", "rate_limit", "context_timeout"}:
                    break
            elif exc.health in {"pr_not_open", "snapshot_changed"}:
                reasons["snapshot_changed"] = None
            elif phase == "metadata" and exc.status_code not in {403, 404}:
                reasons["unsupported_metadata"] = None
            else:
                reasons["no_authorized_matching_subscription"] = None
    if transient is not None:
        exc, phase = transient
        if reconciled:
            logger.info("Review reconciliation deferred outcome=%s_unavailable", phase)
            raise exc
        return None, f"{phase}_unavailable", None
    for reason in ("unsupported_metadata", "snapshot_changed", "language_excluded", "target_branch_excluded",
                   "no_authorized_matching_subscription", "monitoring_disabled"):
        if reason in reasons:
            return None, reason, reasons[reason]
    return None, "no_authorized_matching_subscription", None


def ingest_pull_request(db: Session, payload: PullRequestWebhook, delivery_id: str, *,
                        reconciled=False, dry_run=False, verify_snapshot=None, github=None,
                        verified_grant=None) -> dict:
    metadata, incoming = payload.repository, payload.pull_request
    repo = db.scalar(select(Repository).where(Repository.github_repository_id == metadata.id))
    if repo is None:
        logger.info("Review admission skipped outcome=repository_not_monitored")
        db.rollback()
        return {"status": "ignored", "reason": "repository_not_monitored"}
    # Other writers take connection locks before the repository lock. The
    # connection locks also serialize settings edits with eligibility/admission.
    connections = [connection for connection in active_connections(db, repository_id=repo.id)
                   if payload.installation is None or connection.installation_id == payload.installation.id]
    lock_repository(db, repo.id)
    db.refresh(repo)
    policies = subscriptions(db, repo.id, connections)
    if not policies:
        logger.info("Review admission skipped outcome=repository_not_monitored")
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
    if delivery_was_recorded(db, delivery_id):
        return ignored("duplicate", already_delivered=True)
    head, base = incoming.head.sha, incoming.base.sha
    pr = db.scalar(select(PullRequest).where(
        PullRequest.repository_id == repo.id, PullRequest.number == incoming.number,
    ).execution_options(populate_existing=True))
    if pr and pr.reviews_purged_at is not None:
        return ignored("review_history_deleted")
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

    owner = snapshot = None
    observed_branch = incoming.base.ref
    if existing is None:
        owner, reason, snapshot = eligible_subscription(
            db, repo, incoming, connections, policies, github, reconciled=reconciled, verified_grant=verified_grant)
        if reason is not None:
            logger.info("Review admission skipped outcome=%s", reason)
            if (pr is not None and not dry_run and snapshot is not None
                    and reason in {"target_branch_excluded", "language_excluded"}):
                # Keep existing history truthful even when a new live
                # snapshot will not receive an attempt.
                pr.head_sha, live_base, pr.base_branch, _ = snapshot
                pr.head_branch = incoming.head.ref
                pr.snapshot_requires_live = True
                if event_at is not None:
                    pr.snapshot_event_at = event_at
                if (prior := snapshot_version(db, pr.id, pr.head_sha, live_base)) is not None:
                    select_current(db, prior)
                else:
                    db.execute(update(ReviewVersion).where(ReviewVersion.pull_request_id == pr.id,
                                                          ReviewVersion.is_current.is_(True)).values(is_current=False))
            db.commit()
            if reason in {"authorization_unavailable", "metadata_unavailable"}:
                raise HTTPException(503, "Review eligibility is temporarily unavailable.")
            return {"status": "ignored", "reason": reason}
        if snapshot is not None:
            observed_branch = snapshot[2]
            if base is None:
                base = snapshot[1]

    verified_live = False
    if reconciled:
        if existing is not None and version and version.is_current:
            db.commit()
            return {"status": "ignored", "reason": "duplicate"}
        # Even a previously admitted snapshot can become current again after
        # a force-push. Revalidate it under the admission lock before selection.
        if snapshot is None and not verify_snapshot():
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
            matches = (snapshot is not None or (verify_snapshot() if verify_snapshot else
                       verify_webhook_snapshot(owner or connections[0].installation_id, metadata, incoming)))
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
        pr.base_branch = observed_branch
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
        if existing is None and delivery_was_recorded(db, delivery_id):
            return {"status": "ignored", "reason": "duplicate"}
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
    correlation = delivery_reference(delivery_id)
    record(db, Event.INSTALLATION, actor_type="github", installation_id=installation_id,
           reason=action, correlation_id=correlation)
    if removed_ids or added_ids:
        repository_ids = dict(db.execute(select(Repository.github_repository_id, Repository.id).where(
            Repository.github_repository_id.in_(removed_ids | added_ids))).all())
        for github_id in sorted(removed_ids | added_ids):
            record(db, Event.REPOSITORY_ACCESS, actor_type="github", installation_id=installation_id,
                   repository_id=repository_ids.get(github_id), github_repository_id=github_id,
                   reason=action, correlation_id=correlation)
    db.commit()
    return {"status": "accepted"}
