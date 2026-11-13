"""Synthetic governance checks, with opt-in migrated PostgreSQL coverage."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.governance import retention as governance
from app.governance.audit import Event, record
from app.governance.routes import router
from app.models import (
    AIQuotaOwner, AIReviewAttempt, AuditEvent, EmailNotification, FindingDecision, MonitoredRepository,
    PullRequest, Repository, RetentionPolicy, Review, ReviewFinding, ReviewStatus, ReviewVersion, User,
    UserRole, ValidationResult, WebhookReviewDelivery,
)
from app.reviews.queue import purged_delivery_key
from app.reviews.history import DecisionRequest, append_decision
from app.reviews import tasks
from test_github import HEADERS, connect
from test_monitored_repositories import context, github_context, put, settings  # noqa: F401

ROOT = "/api/governance/repositories/10"
SHA = "a" * 40
POSTGRES = "postgresql+psycopg://test:test@127.0.0.1:55432/reviewpilot_test"


def add_pr(db, repo, number=1, **review_fields):
    pr = PullRequest(repository_id=repo.id, number=number, base_branch="main", head_branch="topic",
                     head_sha=SHA, github_url=f"https://github.com/test/repo/pull/{number}")
    db.add(pr)
    db.flush()
    review = Review(pull_request_id=pr.id, commit_sha=SHA,
                    **({"status": ReviewStatus.COMPLETED, "summary": "Synthetic review"} | review_fields))
    db.add(review)
    db.flush()
    return pr, review


def add_repo(db, github_id):
    repo = Repository(github_repository_id=github_id, name="repo", owner_login="test",
                      full_name=f"test/repo-{github_id}", github_url=f"https://github.com/test/repo-{github_id}")
    db.add(repo)
    db.flush()
    return repo


def synthetic_policy(db, repo, effective_at, **options):
    row = RetentionPolicy(repository_id=repo.id, effective_at=effective_at, version=1,
                          **({"duration_days": 2, "status": "active", "approved_at": effective_at,
                              "approved_by": uuid4()} | options))
    db.add(row)
    db.flush()
    return row


@pytest.fixture
def authorized(context):
    client, db, *_ = context
    client.app.include_router(router)
    assert connect(context)[0].status_code == 200
    assert put(context, [10]).status_code == 200
    user = db.scalar(select(User))
    user.role = UserRole.ADMIN
    db.commit()
    return client, db, user, db.scalar(select(Repository))


@pytest.mark.parametrize("days", [0, -1, 36501, True, "42"])
def test_policy_validation(days):
    with pytest.raises(ValidationError):
        governance.PolicyRevision(duration_days=days, effective_at="2030-01-01T00:00:00Z", status="draft")


def test_operator_versions_are_prospective_and_audited(authorized):
    _, db, user, repo = authorized
    now = governance.database_now(db)
    future = now + timedelta(days=2)
    revision = governance.PolicyRevision(duration_days=7, effective_at=future, status="draft")
    with pytest.raises(ValueError, match="preceding policy terms"):
        governance.publish_policy(db, repo.id, user.id, revision.model_copy(update={"status": "active"}))
    db.rollback()
    first = governance.publish_policy(db, repo.id, user.id, revision)
    assert first.version == 1 and first.approved_by is None
    second = governance.publish_policy(db, repo.id, user.id, revision.model_copy(update={"status": "approved"}))
    assert second.version == 2 and second.approved_by == user.id
    third = governance.publish_policy(db, repo.id, user.id, revision.model_copy(update={"status": "active"}))
    assert third.version == 3 and governance.policy_status(third, now) == "scheduled"
    db.commit()
    with pytest.raises(ValueError, match="prospective"):
        governance.publish_policy(db, repo.id, user.id, revision.model_copy(update={"effective_at": now - timedelta(days=1)}))
    db.rollback()
    assert db.scalar(select(func.count()).select_from(AuditEvent)
                     .where(AuditEvent.action == "retention_policy_published")) == 3


def test_preview_no_policy_hold_scope_and_permission(authorized, monkeypatch):
    client, db, user, repo = authorized
    old = governance.database_now(db) - timedelta(days=20)
    pr, review = add_pr(db, repo, created_at=old)
    add_pr(db, add_repo(db, 20), number=2, created_at=old)
    db.commit()
    monkeypatch.delenv("REVIEW_RETENTION_MODE", raising=False)
    assert client.get(ROOT + "/retention", headers=HEADERS).json() == {
        "status": "unconfigured", "automatic_execution": False, "policy": None,
    }
    url = ROOT + "/pull-requests/1/deletion-preview"
    assert client.get(url, headers=HEADERS).json()["eligibility"] == "policy_unconfigured"
    result = client.get(url, headers=HEADERS, params={"hypothetical_days": 4})
    assert result.json()["eligibility"] == "hypothetically_eligible"
    assert result.json()["record_counts"]["reviews"] == 1
    assert result.headers["cache-control"] == "private, no-store"
    assert client.get(ROOT + "/pull-requests/2/deletion-preview", headers=HEADERS).status_code == 404
    assert client.get(url, headers=HEADERS, params={"hypothetical_days": "synthetic-secret"}).status_code == 422
    assert client.post(url, headers=HEADERS).status_code == 405
    governance.set_retention_hold(db, repo.id, pr.id, user.id, held=True)
    db.commit()
    assert client.get(url, headers=HEADERS).json()["eligibility"] == "on_hold"
    assert db.get(Review, review.id).summary == "Synthetic review"
    user.role = UserRole.MEMBER
    db.commit()
    assert client.get(url, headers=HEADERS).status_code == 404
    assert client.get("/api/governance/access", headers=HEADERS).json() == {"repository_governance": False}
    with pytest.raises(PermissionError):
        governance.set_retention_hold(db, repo.id, pr.id, user.id, held=False)


def test_bounded_dry_run_and_effective_date(authorized, monkeypatch):
    _, db, _, repo = authorized
    now = governance.database_now(db)
    policy = synthetic_policy(db, repo, now - timedelta(days=10))
    for number in range(1, 30):
        add_pr(db, repo, number, created_at=now - timedelta(days=4))
    legacy, _ = add_pr(db, repo, 30, created_at=now - timedelta(days=11))
    running, _ = add_pr(db, repo, 31, status=ReviewStatus.RUNNING, created_at=now - timedelta(days=4))
    db.commit()
    assert governance.eligibility(db, legacy, policy, now) == "outside_effective_scope"
    assert governance.eligibility(db, running, policy, now) == "active_work"
    monkeypatch.setenv("REVIEW_RETENTION_MODE", "preview")
    assert governance.run_retention(db, limit=1000) == {"candidates": 25, "deleted": 0, "failed": 0, "skipped": 0}
    assert db.scalar(select(func.count()).select_from(Review)) == 31
    monkeypatch.setenv("REVIEW_RETENTION_MODE", "execute")
    assert governance.delete_history(db, repo.id, legacy.id) == "execution_disabled"


def test_audit_pagination_filters_safe_metadata_and_revocation(authorized):
    client, db, user, repo = authorized
    other = add_repo(db, 20)
    for event in (Event.BRANCHES, Event.LANGUAGES, Event.MONITORING):
        record(db, event, actor_id=user.id, repository_id=repo.id)
    record(db, Event.REPOSITORY_ACCESS, actor_type="github", repository_id=other.id, reason="removed")
    with pytest.raises(ValueError, match="Invalid audit reason"):
        record(db, Event.DELETED, reason="synthetic-secret")
    db.commit()
    url = ROOT + "/audit-events"
    response = client.get(url, headers=HEADERS, params={"limit": 2, "event_type": "configuration"})
    assert response.status_code == 200
    assert "synthetic-secret" not in response.text
    first = response.json()
    assert len(first["events"]) == 2 and first["next_before"]
    assert all(row["actor_id"] == str(user.id) for row in first["events"])
    second = client.get(url, headers=HEADERS, params={"limit": 2, "event_type": "configuration",
                                                      "before": first["next_before"]}).json()
    assert not {row["id"] for row in first["events"]} & {row["id"] for row in second["events"]}
    filtered = client.get(url, headers=HEADERS, params={
        "resource_type": "subscription", "outcome": "succeeded", "actor_id": str(user.id),
        "from_at": "2000-01-01T00:00:00Z", "until_at": "2100-01-01T00:00:00Z",
    })
    assert filtered.status_code == 200 and len(filtered.json()["events"]) == 4
    assert client.get(url, headers=HEADERS, params={"from_at": "2100-01-01T00:00:00Z",
                                                   "until_at": "2000-01-01T00:00:00Z"}).status_code == 422
    assert client.get(url, headers=HEADERS, params={"limit": 51}).status_code == 422
    assert client.get(url, headers=HEADERS, params={"event_type": "' OR 1=1"}).status_code == 422
    assert client.get(url, headers=HEADERS, params={"before": str(uuid4())}).status_code == 404
    selection = db.scalar(select(MonitoredRepository))
    selection.is_active = False
    db.commit()
    assert client.get(url, headers=HEADERS).status_code == 404


def test_disposition_replay_has_one_content_free_link(authorized):
    _, db, user, repo = authorized
    _, review = add_pr(db, repo)
    finding = ReviewFinding(review_id=review.id, category="test", severity="Low", title="Finding",
                            explanation="Details", recommended_action="Fix it")
    db.add(finding)
    db.flush()
    payload = DecisionRequest(action="dismiss", expected_revision=0, request_id=uuid4(),
                              rationale="Synthetic rationale excluded from audit")
    decision = append_decision(db, finding, user.id, payload)
    db.commit()
    assert append_decision(db, finding, user.id, payload).id == decision.id
    db.commit()
    event = db.scalars(select(AuditEvent).where(AuditEvent.event_type == "disposition")).one()
    assert event.related_event_id == decision.id and event.reason == "dismiss"
    assert event.correlation_id == payload.request_id and event.actor_id == user.id


def migrate(schema, action, revision, *, succeed=True):
    result = subprocess.run([sys.executable, "-m", "alembic", action, revision],
                            capture_output=True, text=True, cwd=Path(__file__).resolve().parents[1],
                            env={**os.environ, "DATABASE_URL": POSTGRES, "PGOPTIONS": f"-c search_path={schema}"})
    assert (result.returncode == 0) == succeed, result.stderr
    return result


@pytest.fixture
def migrated():
    if os.getenv("REVIEWPILOT_SECURITY_POSTGRES") != "1":
        pytest.skip("Requires opt-in disposable local PostgreSQL")
    schema = "req010_" + uuid4().hex
    admin = create_engine(POSTGRES)
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(POSTGRES, connect_args={"options": f"-csearch_path={schema}"})


    try:
        migrate(schema, "upgrade", "0014")
        with Session(engine) as db:
            legacy_repo = add_repo(db, 555)
            legacy_pr = uuid4()
            legacy_review = uuid4()
            db.execute(text("INSERT INTO pull_requests (id, repository_id, number, head_sha, base_branch, "
                            "head_branch, github_url) VALUES (:id, :repo, 1, :sha, 'main', 'topic', :url)"),
                       {"id": legacy_pr, "repo": legacy_repo.id, "sha": SHA,
                        "url": "https://github.com/test/repo/pull/1"})
            db.execute(text("INSERT INTO reviews (id, pull_request_id, commit_sha, summary) "
                            "VALUES (:id, :pr, :sha, 'Legacy synthetic report')"),
                       {"id": legacy_review, "pr": legacy_pr, "sha": SHA})
            db.commit()
        migrate(schema, "upgrade", "head")
        yield engine, legacy_review, schema
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


def test_postgres_legacy_audit_role_and_timestamp(migrated):
    engine, legacy, schema = migrated
    migrate(schema, "downgrade", "0014")
    migrate(schema, "upgrade", "head")
    role = "req010_role_" + uuid4().hex
    with engine.begin() as db:
        db.execute(text(f'CREATE ROLE "{role}"'))
        db.execute(text(f'GRANT USAGE ON SCHEMA "{schema}" TO "{role}"'))
        db.execute(text(f'GRANT SELECT, INSERT ON security_audit_events TO "{role}"'))
    try:
        with Session(engine) as db:
            review = db.get(Review, legacy)
            assert review.summary == "Legacy synthetic report" and review.pull_request.reviews_purged_at is None
            db.execute(text(f'SET LOCAL ROLE "{role}"'))
            db.execute(text("INSERT INTO security_audit_events "
                            "(id, created_at, event_type, actor_type, target_type, action, outcome) "
                            "VALUES (:id, '2000-01-01', 'authorization', 'system', 'connection', 'connected', 'succeeded')"),
                       {"id": uuid4()})
            assert db.scalar(select(AuditEvent.created_at)).year > 2000
            db.commit()
        for statement in ("UPDATE security_audit_events SET action = 'tampered'",
                          "DELETE FROM security_audit_events", "TRUNCATE security_audit_events"):
            for unprivileged in (True, False):
                with Session(engine) as db, pytest.raises(DBAPIError, match="permission denied|append-only"):
                    if unprivileged:
                        db.execute(text(f'SET LOCAL ROLE "{role}"'))
                    db.execute(text(statement))
        with Session(engine) as db:
            assert db.scalar(select(func.count()).select_from(AuditEvent)) == 1
        barrier = Barrier(4)

        def append_event(actor_id):
            with Session(engine) as db:
                barrier.wait(timeout=5)
                record(db, Event.CONNECT, actor_id=actor_id)
                db.commit()

        actors = [uuid4() for _ in range(4)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(append_event, actors))
        with Session(engine) as db:
            assert set(db.scalars(select(AuditEvent.actor_id).where(AuditEvent.actor_id.is_not(None)))) == set(actors)
        assert "Governance rollback would remove" in migrate(schema, "downgrade", "0014", succeed=False).stderr
    finally:
        with engine.begin() as db:
            db.execute(text(f'DROP OWNED BY "{role}"'))
            db.execute(text(f'DROP ROLE "{role}"'))


def test_postgres_concurrent_cleanup_dependencies_and_retry(migrated, monkeypatch):
    engine, legacy, _ = migrated
    monkeypatch.setenv("REVIEW_RETENTION_MODE", "execute")
    with Session(engine) as db:
        now = governance.database_now(db)
        repo = add_repo(db, 10)
        pr, review = add_pr(db, repo, created_at=now - timedelta(days=5),
                            analysis_provenance={"context": "synthetic context"})
        version = ReviewVersion(pull_request_id=pr.id, head_sha=SHA, base_sha="b" * 40)
        actor = User(email="operator@example.test", role=UserRole.ADMIN)
        db.add_all([version, actor, AIQuotaOwner(installation_id=123)])
        db.flush()
        review.version_id = version.id
        finding = ReviewFinding(review_id=review.id, severity="Low", category="test", title="Title",
                                explanation="Details", recommended_action="Fix it")
        db.add(finding)
        db.flush()
        db.add_all([
            ValidationResult(review_id=review.id, finding_id=finding.id, kind="Lint", output="Synthetic"),
            EmailNotification(review_id=review.id, recipient_email="fake@example.test"),
            AIReviewAttempt(review_id=review.id, installation_id=123, attempted_at=now, expires_at=now),
            WebhookReviewDelivery(id="synthetic-delivery", review_id=review.id),
        ])
        append_decision(db, finding, actor.id, DecisionRequest(action="acknowledge", expected_revision=0, request_id=uuid4()))
        synthetic_policy(db, repo, now - timedelta(days=10))
        record(db, Event.TOOL_STARTED, repository_id=repo.id, target_id=review.id, tool="ruff")
        db.commit()
        repo_id, pr_id, review_id, actor_id = repo.id, pr.id, review.id, actor.id
        assert governance.run_retention(db)["candidates"] == 0
        assert governance.preview(db, pr, governance.latest_policy(db, repo_id))["eligibility"] == "external_cleanup_unverified"
        governance.attest_external_cleanup(db, repo_id, pr_id, actor_id, uuid4())
        db.commit()
        assert governance.candidates(db, 10) == [(repo_id, pr_id)]
    with Session(engine) as db, pytest.raises(DBAPIError, match="append-only"):
        db.execute(text("DELETE FROM finding_decisions"))
    barrier = Barrier(2)

    def remove():
        with Session(engine) as db:
            barrier.wait(timeout=5)
            result = governance.delete_history(db, repo_id, pr_id)
            db.commit()
            return result

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: remove(), range(2))) == ["already_deleted", "deleted"]
    monkeypatch.setattr(tasks, "SessionLocal", lambda: Session(engine))
    tasks._run_review(review_id)
    from fastapi import HTTPException, Response
    from app.reviews import routes as review_routes
    monkeypatch.setattr(review_routes, "grants", lambda *_: {repo_id: "test/repo-10"})
    with Session(engine) as db, pytest.raises(HTTPException) as unavailable:
        review_routes.export_review(review_id, db.get(User, actor_id), db, Response())
    assert unavailable.value.status_code == 404
    with Session(engine) as db:
        assert db.get(PullRequest, pr_id).reviews_purged_at
        assert db.get(Review, review_id) is None and db.get(Review, legacy)
        assert db.get(AIReviewAttempt, review_id) and db.get(WebhookReviewDelivery, purged_delivery_key("synthetic-delivery"))
        for table in (ReviewFinding, ValidationResult, ReviewVersion, FindingDecision, EmailNotification):
            assert db.scalar(select(func.count()).select_from(table)) == 0
        events = db.scalars(select(AuditEvent).where(AuditEvent.target_id == pr_id)).all()
        assert {event.action for event in events} == {
            "external_cleanup_verified", "deletion_requested", "review_history_deleted",
        }
        assert governance.run_retention(db)["deleted"] == 0
    with Session(engine) as db, pytest.raises(DBAPIError, match="Review history was purged"):
        db.add(Review(pull_request_id=pr_id, commit_sha="c" * 40))
        db.flush()
    with Session(engine) as db, pytest.raises(DBAPIError, match="fence is immutable"):
        db.get(PullRequest, pr_id).reviews_purged_at = None
        db.flush()


def test_postgres_failure_rolls_back_and_is_retryable(migrated, monkeypatch):
    engine, _, _ = migrated
    monkeypatch.setenv("REVIEW_RETENTION_MODE", "execute")
    with Session(engine) as db:
        now = governance.database_now(db)
        repo = add_repo(db, 10)
        pr, review = add_pr(db, repo, created_at=now - timedelta(days=5))
        synthetic_policy(db, repo, now - timedelta(days=10))
        db.commit()
        repo_id, pr_id, review_id = repo.id, pr.id, review.id
        original = governance.record

        def fail_completion(session, event, **fields):
            if event == Event.DELETED:
                raise RuntimeError("synthetic secret must never appear")
            original(session, event, **fields)

        monkeypatch.setattr(governance, "record", fail_completion)
        assert governance.run_retention(db) == {"candidates": 1, "deleted": 0, "failed": 1, "skipped": 0}
        assert db.get(Review, review_id) and db.get(PullRequest, pr_id).reviews_purged_at is None
        error = db.scalars(select(AuditEvent).where(AuditEvent.target_id == pr_id)).one()
        assert error.reason == "execution_error"
        assert governance.candidates(db, 1) == []
        monkeypatch.setattr(governance, "record", original)
        assert governance.delete_history(db, repo_id, pr_id) == "deleted"
        db.commit()


def test_monitoring_audit_uses_actual_changes(authorized):
    client, db, user, repo = authorized
    url = "/api/repositories/10/monitoring-policy"
    baseline = client.get(url, headers=HEADERS).json()
    edited = {**baseline, "enabled": False, "branches": ["main"], "languages": ["Python"]}
    assert client.put(url, json=edited, headers=HEADERS).status_code == 200
    assert client.put(url, json=edited, headers=HEADERS).status_code == 409
    rows = db.scalars(select(AuditEvent).where(AuditEvent.repository_id == repo.id)).all()
    assert sorted(row.action for row in rows) == [
        "branch_policy_changed", "language_policy_changed", "monitoring_changed", "monitoring_changed",
    ]
    assert all(row.actor_id == user.id for row in rows)


def test_governance_inventory_names_storage_categories():
    path = Path(__file__).resolve().parents[2] / "docs/security/REQ-010-data-governance-policy.md"
    inventory = path.read_text()
    for category in ("Identity and credentials", "Repository and PR metadata", "AI reviews and human decisions",
                     "Repository context", "Validation", "Operational metadata", "Audit metadata"):
        assert category in inventory
