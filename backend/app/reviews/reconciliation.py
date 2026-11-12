"""Bounded discovery of missed PR events using live user and App grants."""

from datetime import timedelta
from hashlib import sha256
import logging
import os
from time import monotonic
from uuid import uuid4

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.config import get_github_settings
from app.github.access import accessible_repositories, active_connections, selected_repositories, user_token
from app.github.service import GitHubError, GitHubService
from app.models import ConnectionStatus, GitHubConnection, MonitoredRepository, Repository
from app.models.review import ReconciliationCheckpoint as Checkpoint
from app.reviews.recovery import setting
from app.reviews.results import ReviewProcessingError
from app.webhooks.schemas import GitHubPullRequest, PullRequestWebhook
from app.webhooks.service import ingest_pull_request

logger = logging.getLogger(__name__)


def mode():
    value = os.getenv("REVIEW_RECONCILIATION_MODE", "off")
    if value not in {"off", "dry_run", "admit"}:
        raise ValueError("Invalid review reconciliation mode")
    return value


def monitored():
    return select(Repository.id).where(
        Repository.is_archived.is_(False),
        select(MonitoredRepository.id).join(
            GitHubConnection, MonitoredRepository.github_connection_id == GitHubConnection.id,
        ).where(
            MonitoredRepository.repository_id == Repository.id,
            MonitoredRepository.is_active.is_(True),
            GitHubConnection.user_id == MonitoredRepository.user_id,
            GitHubConnection.status == ConnectionStatus.CONNECTED,
            GitHubConnection.encrypted_user_credentials.is_not(None),
            GitHubConnection.installation_id.is_not(None),
        ).exists(),
    ).order_by(Repository.id).limit(1)


def grant_for(db, github, repo):
    for connection in active_connections(db, repository_id=repo.id):
        if not selected_repositories(db, connection, repo.id):
            continue
        try:
            token = user_token(db, github, connection)
            grant = accessible_repositories(db, github, connection, {repo.github_repository_id}, token).get(
                repo.github_repository_id)
        except GitHubError as exc:
            if exc.health in {"rate_limit", "scan_budget"}:
                raise
            continue
        if grant is not None and not (grant.archived or grant.disabled):
            return connection.id, connection.installation_id, grant, token
    return None


def reconcile(db, clock, *, service_factory=None):
    selected_mode = mode()
    if selected_mode == "off":
        return
    service_factory = service_factory or (lambda: GitHubService(get_github_settings()))
    github = service_factory()
    github.request_budget = setting("RECONCILE_REQUESTS", 60, 5, 500)
    github.request_deadline = monotonic() + 40
    repos_limit = setting("RECONCILE_REPOSITORIES", 3, 1, 20)
    pr_limit = setting("RECONCILE_PULL_REQUESTS", 30, 10, 200)
    admission_limit = setting("RECONCILE_ADMISSIONS", 3, 1, 20)
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    db.execute(insert(Checkpoint).values(id=1).on_conflict_do_nothing(index_elements=["id"]))
    now = clock(db)
    token = str(uuid4())
    claimed = db.execute(update(Checkpoint).where(
        Checkpoint.id == 1, or_(Checkpoint.lease_until.is_(None), Checkpoint.lease_until <= now),
    ).values(lease_until=now + timedelta(seconds=120), lease_token=token)
      .returning(Checkpoint.repository_id, Checkpoint.pr_page, Checkpoint.pr_offset)).one_or_none()
    db.commit()
    if claimed is None:
        return

    cursor, page, offset = claimed
    inspected = admitted = discovered = 0
    paused_until = None
    try:
        for _ in range(repos_limit):
            if pr_limit - inspected < 10 or admitted >= admission_limit:
                break
            repo_id = db.scalar(monitored().where(Repository.id >= cursor) if cursor else monitored())
            if repo_id is None:
                cursor, page, offset = None, 1, 0
                break
            if repo_id != cursor:
                cursor, page, offset = repo_id, 1, 0
            repo = db.get(Repository, repo_id)
            grant = grant_for(db, github, repo)
            db.commit()
            if grant is None:
                logger.info("Review reconciliation skipped outcome=authorization")
            if grant is not None:
                _, _, metadata, credential = grant
                try:
                    rows = github.open_pull_requests(credential, metadata.full_name, page)
                except GitHubError as exc:
                    if exc.health not in {"forbidden", "disconnected"}:
                        raise
                    rows = []
                del credential
                page_finished = True
                for raw in rows[offset:]:
                    if admitted >= admission_limit:
                        page_finished = False
                        break
                    inspected += 1
                    try:
                        pr = GitHubPullRequest.model_validate(raw)
                    except ValidationError:
                        offset += 1
                        continue
                    if pr.base.sha is None or pr.state != "open" or pr.merged:
                        offset += 1
                        continue
                    live = grant_for(db, github, repo)
                    if live is None:
                        db.commit()
                        rows = []
                        break
                    _, _, metadata, credential = live
                    payload = PullRequestWebhook.model_validate({
                        "repository": {**metadata.model_dump(), "owner": {"login": metadata.owner_login}},
                        "pull_request": pr.model_dump(),
                    })
                    # Ignore equivalent work via the same repository lock and
                    # semantic identity used by webhooks and manual retries.
                    def current():
                        try:
                            return github.retry_snapshot(credential, metadata.full_name, metadata.id, pr.number) == (
                                pr.head.sha, pr.base.sha)
                        except GitHubError as exc:
                            if exc.health in {"forbidden", "disconnected", "pr_not_open"}:
                                return False
                            raise

                    key = f"reconciliation:{metadata.id}:{pr.number}:{pr.head.sha}:{pr.base.sha}:{pr.updated_at}"
                    try:
                        result = ingest_pull_request(db, payload, key, reconciled=True,
                                                     dry_run=selected_mode == "dry_run", verify_snapshot=current,
                                                     github=github, verified_grant=live)
                    except (HTTPException, ReviewProcessingError) as exc:
                        # Persist any user credential rotation, but no admission
                        # writes have occurred before the capacity checks.
                        if (getattr(exc, "status_code", None) != 429
                                and getattr(exc, "code", None) not in {"quota", "concurrency"}):
                            raise
                        db.commit()
                        logger.info("Review reconciliation deferred outcome=capacity")
                    else:
                        outcome = result["status"]
                        admitted += outcome == "accepted"
                        if outcome == "ignored":
                            logger.info("Review reconciliation skipped outcome=%s", result["reason"])
                        if outcome in {"accepted", "candidate"}:
                            discovered += 1
                            logger.info("Review reconciliation candidate fingerprint=%s outcome=%s",
                                        sha256(key.encode()).hexdigest()[:24], outcome)
                    finally:
                        del credential
                    offset += 1
                if not page_finished:
                    break
                if len(rows) == 10:
                    page, offset = page + 1, 0
                    continue
            cursor, page, offset = db.scalar(monitored().where(Repository.id > repo_id)), 1, 0
            db.commit()
            if cursor is None:
                break
    except GitHubError as exc:
        # A GitHub failure occurs before admission writes; keep any rotated
        # credential from the live checks rather than discarding it.
        db.commit()
        if exc.health == "rate_limit":
            now = clock(db)
            paused_until = min(max(exc.retry_after or now + timedelta(minutes=5), now + timedelta(minutes=1)),
                               now + timedelta(days=1))
        elif exc.health not in {"scan_budget", "context_timeout"} and cursor is not None:
            # A bad repository response must not block other repositories.
            cursor, page, offset = db.scalar(monitored().where(Repository.id > cursor)), 1, 0
        logger.info("Review reconciliation interrupted outcome=%s", "rate_limit" if paused_until else "upstream_or_budget")
    finally:
        db.rollback()
        db.execute(update(Checkpoint).where(Checkpoint.id == 1, Checkpoint.lease_token == token)
                   .values(repository_id=cursor, pr_page=page, pr_offset=offset,
                           lease_until=paused_until, lease_token=None))
        db.commit()
        logger.info("Review reconciliation mode=%s inspected=%s discovered=%s admitted=%s",
                    selected_mode, inspected, discovered, admitted)
