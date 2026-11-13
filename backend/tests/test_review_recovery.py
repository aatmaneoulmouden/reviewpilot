"""REQ-007 behavior with SQLite, controlled clocks, and mocked external HTTP."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import httpx
import pytest
from sqlalchemy import select

from app.github import routes as github_routes
from app.models import AIReviewAttempt, MonitoredRepository, Review, ReviewStatus
from app.reviews import recovery, tasks
from app.reviews.reconciliation import reconcile
from app.validation import executor
from test_review_processing import BASE, SHA, pipeline, settings
from test_review_tasks import context
from test_validation import RecordingExecutor, attach_snapshot_handler


def force_due(monkeypatch, sessions, identity):
    with sessions() as db:
        due = tasks.utc(db.get(Review, identity).retry_at)
    monkeypatch.setattr(tasks, "clock", lambda _: due + timedelta(seconds=1))
    return due


def test_backoff_is_bounded_and_jitter_is_injectable(monkeypatch):
    monkeypatch.setenv("REVIEW_RETRY_BASE_SECONDS", "10")
    monkeypatch.setenv("REVIEW_RETRY_MAX_SECONDS", "25")
    assert [recovery.delay(n, sample=lambda: 0).total_seconds() for n in range(1, 5)] == [10, 20, 25, 25]
    assert recovery.delay(4, sample=lambda: 1) == timedelta(seconds=18.75)


@pytest.mark.parametrize("failure", ["recover", "revoked", "base_moved", "exhausted", "rate_limit"])
def test_transient_diff_retry_is_durable_bounded_and_pinned(pipeline, monkeypatch, failure):
    sessions, identity, state = pipeline
    service = github_routes.get_github_service()
    original = service.transport.handler
    monkeypatch.setenv("REVIEW_RETRY_MAX_PER_STAGE", "1")
    if failure == "rate_limit":
        response = httpx.Response(403, headers={"retry-after": "180"}, json={})
    else:
        response = httpx.Response(503, json={"private": "a sensitive response"})
    service.transport.handler = lambda req: response if "/compare/" in req.url.path else original(req)
    tasks.review_pull_request.run(str(identity))
    tasks.review_pull_request.run(str(identity))  # Early duplicate must not claim the retry.
    with sessions.begin() as db:
        row = db.get(Review, identity)
        assert row.status == ReviewStatus.QUEUED and row.pinned_base_sha == BASE
        assert row.recovery["stages"]["diff"]["retry_count"] == 1 and row.retry_at is not None
        assert not state["ai_calls"] and db.get(AIReviewAttempt, identity) is None
        if failure == "rate_limit":
            assert tasks.utc(row.retry_at) - tasks.clock(db) >= timedelta(seconds=175)
        if failure == "revoked":
            db.scalar(select(MonitoredRepository)).is_active = False
    if failure not in {"exhausted"}:
        service.transport.handler = original
    if failure == "base_moved":
        state["metadata"]["base"]["sha"] = "e" * 40
    force_due(monkeypatch, sessions, identity)
    if failure in {"recover", "rate_limit"}:
        tasks.review_pull_request.run(str(identity))
        assert len(state["ai_calls"]) == 1
    else:
        with pytest.raises(RuntimeError):
            tasks.review_pull_request.run(str(identity))
        assert not state["ai_calls"]
        with sessions() as db:
            row = db.get(Review, identity)
            dead = row.recovery["dead_letter"]
            assert row.status == ReviewStatus.FAILED
            assert dead["code"] == {"revoked": "authorization", "base_moved": "snapshot",
                                    "exhausted": "github"}[failure]
            assert "sensitive response" not in str(row.recovery)


def test_paid_timeout_never_schedules_replay(pipeline):
    sessions, identity, state = pipeline
    state["timeout"] = True
    with pytest.raises(RuntimeError, match="provider request failed"):
        tasks.review_pull_request.run(str(identity))
    tasks.review_pull_request.run(str(identity))
    with sessions() as db:
        row = db.get(Review, identity)
        assert row.status == ReviewStatus.FAILED and row.retry_at is None
        assert row.recovery["dead_letter"]["category"] == "ambiguous"
        assert db.get(AIReviewAttempt, identity) is not None
    assert len(state["ai_calls"]) == 1


def test_validation_only_retry_preserves_findings_and_paid_operation(pipeline, monkeypatch):
    sessions, identity, state = pipeline
    attach_snapshot_handler(state)
    monkeypatch.setenv("REVIEW_VALIDATION_ENABLED", "true")
    monkeypatch.setattr(executor, "approved_executor", lambda: None)
    tasks.review_pull_request.run(str(identity))
    with sessions() as db:
        row = db.get(Review, identity)
        finding_id = row.findings[0].id
        assert row.status == ReviewStatus.QUEUED and row.recovery["stage"] == "validation"
        assert row.validation_report is None
    boundary = RecordingExecutor()
    monkeypatch.setattr(executor, "approved_executor", lambda: boundary)
    force_due(monkeypatch, sessions, identity)
    gate = Barrier(2)

    def deliver():
        gate.wait(timeout=5)
        tasks.review_pull_request.run(str(identity))

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: deliver(), range(2)))
    with sessions() as db:
        row = db.get(Review, identity)
        assert row.status == ReviewStatus.COMPLETED
        assert [finding.id for finding in row.findings] == [finding_id]
        assert row.validation_report["status"] == "completed"
    assert len(state["ai_calls"]) == 1 and len(boundary.jobs) == 2


@pytest.mark.parametrize("mode, revoked, moved, expected", [
    ("off", False, False, 0), ("dry_run", False, False, 1), ("admit", False, False, 1),
    ("admit", True, False, 0), ("admit", False, True, 0),
])
def test_reconciliation_obeys_rollout_live_snapshot_and_dedup(pipeline, monkeypatch, caplog,
                                                               mode, revoked, moved, expected):
    sessions, identity, _ = pipeline
    monkeypatch.setenv("REVIEW_RECONCILIATION_MODE", mode)
    monkeypatch.setenv("AI_REVIEW_MAX_CONCURRENT", "10")
    github = github_routes.get_github_service()
    original = github.transport.handler
    checks = []

    def handler(req):
        if req.url.path.endswith("/pulls"):
            checks.append(req)
            assert req.url.params["per_page"] == "10"
            return httpx.Response(200, json=[{
                "number": 1, "state": "open", "merged": False,
                "html_url": "https://github.com/octocat/project/pull/1",
                "base": {"ref": "main", "sha": BASE},
                "head": {"ref": "work", "sha": "c" * 40},
            }])
        if req.url.path.endswith("/pulls/1"):
            return httpx.Response(200, json={"number": 1, "state": "open", "merged": False,
                                          "base": {"repo": {"id": 10}, "sha": BASE},
                                          "head": {"sha": SHA if moved else "c" * 40}})
        return original(req)

    github.transport.handler = handler
    with sessions.begin() as db:
        db.get(Review, identity).status = ReviewStatus.COMPLETED
        if revoked:
            db.scalar(select(MonitoredRepository)).is_active = False
    with sessions() as db, caplog.at_level("INFO"):
        reconcile(db, tasks.clock, service_factory=lambda: github)
        reconcile(db, tasks.clock, service_factory=lambda: github)
        created = list(db.scalars(select(Review).where(Review.reconciliation_source.is_(True))))
        assert len(created) == (expected if mode == "admit" else 0)
        assert ("discovered=1" in caplog.text) == bool(expected)
        if created:
            row, = created
            assert row.commit_sha == "c" * 40 and row.pinned_base_sha == BASE
        if mode == "off" or revoked:
            assert not checks


def test_stale_paid_worker_is_terminalized_and_fenced(pipeline):
    from app.reviews.quotas import reserve_invocation

    sessions, identity, state = pipeline
    with sessions.begin() as db:
        row = db.get(Review, identity)
        row.started_at = tasks.clock(db) - timedelta(seconds=901)
        row.status = ReviewStatus.RUNNING
        row.claim_token = "old-claim"
    with sessions() as db:
        reserve_invocation(db, db.get(Review, identity), 789)
    tasks.recover_reviews.run()
    tasks.review_pull_request.run(str(identity))
    with sessions() as db:
        row = db.get(Review, identity)
        assert row.status == ReviewStatus.FAILED and row.recovery["dead_letter"]["category"] == "ambiguous"
        assert recovery.running_row(db, identity, "old-claim") is None
        assert db.get(AIReviewAttempt, identity) is not None
    assert not state["ai_calls"]


def test_reconciliation_resumes_inside_page_when_request_budget_runs_out(pipeline, monkeypatch, caplog):
    from app.models.review import ReconciliationCheckpoint

    sessions, _, _ = pipeline
    monkeypatch.setenv("REVIEW_RECONCILIATION_MODE", "dry_run")
    monkeypatch.setenv("REVIEW_RECONCILE_REQUESTS", "6")
    github = github_routes.get_github_service()
    original = github.transport.handler
    detailed = []

    def handler(req):
        if req.url.path.endswith("/pulls"):
            return httpx.Response(200, json=[{
                "number": n, "state": "open", "merged": False,
                "html_url": f"https://github.com/octocat/project/pull/{n}",
                "base": {"ref": "main", "sha": BASE},
                "head": {"ref": "work", "sha": SHA},
            } for n in (2, 3)])
        if "/pulls/" in req.url.path:
            number = int(req.url.path.rsplit("/", 1)[-1])
            detailed.append(number)
            return httpx.Response(200, json={"number": number, "state": "open", "merged": False,
                                          "base": {"repo": {"id": 10}, "sha": BASE},
                                          "head": {"sha": SHA}})
        return original(req)

    github.transport.handler = handler
    with sessions() as db, caplog.at_level("INFO"):
        reconcile(db, tasks.clock, service_factory=lambda: github)
        assert detailed == [2] and db.get(ReconciliationCheckpoint, 1).pr_offset == 1
        reconcile(db, tasks.clock, service_factory=lambda: github)
        assert detailed == [2, 3] and db.get(ReconciliationCheckpoint, 1).pr_offset == 0
        assert caplog.text.count("outcome=candidate") == 2
        assert db.query(Review).count() == 1


def test_partial_email_isolated_from_paid_analysis_and_validation(pipeline, monkeypatch):
    from sqlalchemy import select
    from app.models import MonitoredRepository, NotificationPreference, ReviewEmail
    from app.notifications import delivery, tasks as email_tasks
    from app.notifications.provider import Settings, Submission

    sessions, identity, state = pipeline
    attach_snapshot_handler(state)
    monkeypatch.setenv("REVIEW_VALIDATION_ENABLED", "true")
    monkeypatch.setenv("REVIEW_RETRY_MAX_PER_STAGE", "0")
    monkeypatch.setattr(executor, "approved_executor", lambda: None)
    monkeypatch.setattr(email_tasks.dispatch_email, "apply_async", lambda **_: None)
    config = Settings("mock", "https://app.example.test", "test@example.test", "")
    monkeypatch.setattr("app.notifications.outbox.settings", lambda: config)
    monkeypatch.setattr(delivery, "settings", lambda: config)
    monkeypatch.setattr(delivery, "verified_email", lambda user: user.email)
    monkeypatch.setattr(delivery, "has_grant", lambda *_: True)

    class RejectingProvider:
        idempotent = False

        def send(self, payload, key):
            assert "Some review results are available" in payload["text"]
            return Submission("failed", "provider_rejected")

    monkeypatch.setattr(delivery, "provider_for", lambda _: RejectingProvider())
    with sessions() as db:
        user_id = db.scalar(select(MonitoredRepository.user_id))
        db.add(NotificationPreference(user_id=user_id, enabled=True, revision=1))
        db.commit()
    tasks.review_pull_request.run(str(identity))
    with sessions() as db:
        review = db.get(Review, identity)
        row = db.scalars(select(ReviewEmail)).one()
        assert row.event == "partial"
        findings = [finding.id for finding in review.findings]
        report = review.validation_report
        assert findings and report
        delivery.deliver(db, row.id)
        assert row.state == "failed" and review.status == ReviewStatus.PARTIAL
        assert [finding.id for finding in review.findings] == findings
        assert review.validation_report == report
    assert len(state["ai_calls"]) == 1
