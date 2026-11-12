"""SEC-F003: real transactions, signed intake and mocked external HTTP only."""
import asyncio
import copy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
from threading import Barrier
from uuid import uuid4

from fastapi import HTTPException
import pytest
from sqlalchemy import create_engine, select, update, text
from sqlalchemy.orm import sessionmaker
from starlette.requests import Request

from app.config import get_review_protection_settings
from app.database import Base
from app.models import AIReviewAttempt, Review, ReviewStatus, WebhookReviewDelivery
from app.reviews import tasks
from app.reviews.quotas import reserve_invocation, release_invocation
from app.reviews.results import ReviewProcessingError
from app.webhooks.routes import read_webhook_body
from app.webhooks.schemas import PullRequestWebhook
from app.webhooks.service import ingest_pull_request
from test_github_webhooks import context as webhook_context, intake_github, monitor, send, PAYLOAD
from test_review_tasks import context as task_context
from test_review_processing import pipeline, settings


@pytest.fixture
def context(task_context):
    return task_context


def streamed(chunks, headers=()):
    seen = []
    source = iter(chunks)
    async def receive():
        chunk = next(source)
        seen.append(chunk)
        return {"type": "http.request", "body": chunk, "more_body": True}
    return Request({"type": "http", "headers": headers}, receive), seen


def test_t002_declared_oversize_never_reads(monkeypatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_MAX_BODY_BYTES", "4")
    request, seen = streamed([b"never"], [(b"content-length", b"5")])
    with pytest.raises(HTTPException) as error:
        asyncio.run(read_webhook_body(request))
    assert error.value.status_code == 413 and seen == []


@pytest.mark.parametrize("length", [None, b"1"])
def test_t003_stream_stops_at_limit(monkeypatch, length):
    monkeypatch.setenv("GITHUB_WEBHOOK_MAX_BODY_BYTES", "4")
    request, seen = streamed([b"123", b"45", b"never"],
                             [] if length is None else [(b"content-length", length)])
    with pytest.raises(HTTPException) as error:
        asyncio.run(read_webhook_body(request))
    assert error.value.status_code == 413 and seen == [b"123", b"45"]


@pytest.mark.parametrize("headers", [
    [(b"content-length", b"-1")], [(b"content-length", b"invalid")],
    [(b"content-length", b"1, 2")], [(b"content-length", b"1"), (b"content-length", b"1")],
    [(b"content-length", b"1"), (b"transfer-encoding", b"chunked")],
])
def test_malformed_size_headers_rejected_without_reading(headers):
    request, seen = streamed([b"never"], headers)
    with pytest.raises(HTTPException) as error:
        asyncio.run(read_webhook_body(request))
    assert error.value.status_code == 400 and not seen


def test_t001_t004_t005_signed_boundary(webhook_context, monkeypatch):
    import json
    body = json.dumps(PAYLOAD).encode()
    monkeypatch.setenv("GITHUB_WEBHOOK_MAX_BODY_BYTES", str(len(body)))
    monitor(webhook_context[1])
    assert send(webhook_context, body=body).status_code == 202
    assert send(webhook_context, body=body, headers={"X-Hub-Signature-256": "bad"}).status_code == 401
    assert send(webhook_context, body=body + b" ").status_code == 413


def test_t006_t007_t010_duplicate_does_not_republish(webhook_context):
    from app.webhooks.routes import review_pull_request
    monitor(webhook_context[1])
    identity = send(webhook_context).json()["review_id"]
    assert send(webhook_context, delivery="equivalent").json()["review_id"] == identity
    assert send(webhook_context, delivery="equivalent").json()["reason"] == "duplicate"
    review_pull_request.delay.assert_called_once()
    row = webhook_context[1].scalar(select(Review))
    row.status = ReviewStatus.COMPLETED
    webhook_context[1].commit()
    assert send(webhook_context, delivery="completed").json()["review_id"] == identity
    review_pull_request.delay.assert_called_once()
    assert webhook_context[1].query(WebhookReviewDelivery).count() == 3


def test_distinct_delivery_id_remains_bound_after_changed_payload(webhook_context):
    monitor(webhook_context[1])
    original = send(webhook_context).json()["review_id"]
    send(webhook_context, delivery="equivalent")
    changed = copy.deepcopy(PAYLOAD)
    changed["pull_request"]["head"]["sha"] = "b" * 40
    assert send(webhook_context, changed, delivery="equivalent").json()["review_id"] == original
    assert webhook_context[1].query(Review).count() == 1
    assert webhook_context[1].scalar(select(Review)).pull_request.head_sha == "a" * 40


def test_t008_t009_distinct_commits_repositories_and_prs(webhook_context):
    monitor(webhook_context[1])
    monitor(webhook_context[1], github_id=20)
    first = send(webhook_context).json()["review_id"]
    payload = copy.deepcopy(PAYLOAD)
    payload["pull_request"]["head"]["sha"] = "b" * 40
    second = send(webhook_context, payload, delivery="new-commit").json()["review_id"]
    payload["repository"].update(id=20, full_name="owner/second", name="second")
    third = send(webhook_context, payload, delivery="other-repo").json()["review_id"]
    payload["pull_request"]["number"] = 8
    fourth = send(webhook_context, payload, delivery="other-pr").json()["review_id"]
    assert len({first, second, third, fourth}) == 4


def test_ingress_installation_scope_and_removed_access(webhook_context):
    monitor(webhook_context[1])
    payload = dict(PAYLOAD, installation={"id": 987})
    assert send(webhook_context, payload).json()["reason"] == "repository_not_monitored"
    assert webhook_context[1].query(Review).count() == 0


@pytest.fixture
def quota_context(task_context):
    sessions, identity, _ = task_context
    with sessions() as db:
        db.get(Review, identity).status = ReviewStatus.RUNNING
        db.commit()
    return sessions, identity


def extra_review(sessions, identity, owner=None):
    with sessions() as db:
        original = db.get(Review, identity)
        row = Review(pull_request_id=original.pull_request_id, commit_sha="b" * 40,
                     status=ReviewStatus.RUNNING, quota_installation_id=owner)
        db.add(row)
        db.commit()
        return row.id


def reserve(sessions, identity, owner=789):
    with sessions() as db:
        reserve_invocation(db, db.get(Review, identity), owner)


def test_t012_t013_durable_quota_and_released_slot(quota_context, monkeypatch):
    sessions, identity = quota_context
    monkeypatch.setenv("AI_REVIEW_QUOTA_LIMIT", "1")
    reserve(sessions, identity)
    with sessions() as db:
        release_invocation(db, identity)
    another = extra_review(sessions, identity)
    with pytest.raises(ReviewProcessingError, match="quota exceeded"):
        reserve(sessions, another)
    with sessions() as db:
        assert db.query(AIReviewAttempt).count() == 1
        assert db.get(AIReviewAttempt, identity).released_at is not None


def test_t011_t018_t019_paid_retry_never_refunded_or_replayed(pipeline):
    sessions, identity, state = pipeline
    state["timeout"] = True
    with pytest.raises(RuntimeError):
        tasks.review_pull_request.run(str(identity))
    with sessions() as db:
        attempt = db.get(AIReviewAttempt, identity)
        assert attempt is not None and attempt.released_at is not None
        db.get(Review, identity).status = ReviewStatus.QUEUED  # Even an explicit reset cannot repay.
        db.commit()
    with pytest.raises(RuntimeError, match="already attempted"):
        tasks.review_pull_request.run(str(identity))
    assert len(state["ai_calls"]) == 1
    with sessions() as db:
        assert db.get(Review, identity).status == ReviewStatus.FAILED
        assert db.query(AIReviewAttempt).count() == 1


def test_failure_before_paid_boundary_consumes_no_usage(pipeline):
    sessions, identity, state = pipeline
    state["metadata"]["body"] = "-----BEGIN PRIVATE KEY-----\nunfinished"
    with pytest.raises(RuntimeError):
        tasks.review_pull_request.run(str(identity))
    with sessions() as db:
        assert db.query(AIReviewAttempt).count() == 0
    assert not state["ai_calls"]


def test_t013_worker_denial_is_terminal_without_http(pipeline, monkeypatch):
    sessions, identity, state = pipeline
    monkeypatch.setenv("AI_REVIEW_QUOTA_LIMIT", "1")
    other = extra_review(sessions, identity)
    reserve(sessions, other)
    with pytest.raises(RuntimeError, match="quota exceeded"):
        tasks.review_pull_request.run(str(identity))
    with sessions() as db:
        row = db.get(Review, identity)
        assert row.status == ReviewStatus.FAILED and row.error_code == "quota"
    assert not state["ai_calls"]


def test_t016_t017_concurrency_release_and_expiration(quota_context, monkeypatch):
    sessions, identity = quota_context
    monkeypatch.setenv("AI_REVIEW_MAX_CONCURRENT", "1")
    reserve(sessions, identity)
    second = extra_review(sessions, identity)
    with pytest.raises(ReviewProcessingError, match="concurrency"):
        reserve(sessions, second)
    with sessions() as db:
        db.get(AIReviewAttempt, identity).expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    reserve(sessions, second)  # Lease recovery does not refund the old usage.
    with sessions() as db:
        release_invocation(db, second)
        assert db.query(AIReviewAttempt).count() == 2
    third = extra_review(sessions, identity)
    reserve(sessions, third)


def test_t017_stale_running_fails_without_replay(task_context):
    sessions, identity, processor = task_context
    with sessions() as db:
        row = db.get(Review, identity)
        row.status = ReviewStatus.RUNNING
        row.started_at = datetime.now(timezone.utc) - timedelta(seconds=901)
        db.commit()
    tasks.recover_reviews.run()
    tasks.review_pull_request.run(str(identity))
    processor.assert_not_called()
    with sessions() as db:
        assert db.get(Review, identity).error_code == "abandoned"


def test_t022_independent_owners_and_t023_shared_installation(quota_context, monkeypatch):
    sessions, identity = quota_context
    monkeypatch.setenv("AI_REVIEW_QUOTA_LIMIT", "1")
    reserve(sessions, identity, 789)
    second = extra_review(sessions, identity)
    with pytest.raises(ReviewProcessingError, match="quota exceeded"):
        reserve(sessions, second, 789)
    reserve(sessions, second, 987)
    with sessions() as db:
        assert {a.installation_id for a in db.scalars(select(AIReviewAttempt))} == {789, 987}


def test_sticky_owner_cannot_fallback(quota_context):
    sessions, identity = quota_context
    with sessions() as db:
        db.get(Review, identity).quota_installation_id = 789
        db.commit()
    with pytest.raises(ReviewProcessingError, match="Reconnect"):
        reserve(sessions, identity, 987)


def test_t024_recovery_without_github_redelivery(task_context, monkeypatch):
    sessions, identity, _ = task_context
    def fail(_):
        raise RuntimeError("private redis credentials")
    monkeypatch.setattr(tasks.review_pull_request, "delay", fail)
    with sessions() as db, pytest.raises(RuntimeError):
        tasks.publish_review(db, identity)
    delivered = []
    monkeypatch.setattr(tasks.review_pull_request, "delay", delivered.append)
    tasks.recover_reviews.run()
    assert delivered == []
    with sessions() as db:
        due = tasks.utc(db.get(Review, identity).retry_at)
    monkeypatch.setattr(tasks, "clock", lambda _: due + timedelta(seconds=1))
    tasks.recover_reviews.run()
    tasks.recover_reviews.run()
    assert delivered == [str(identity)]


def test_successful_publish_lost_message_is_recoverable(task_context, monkeypatch):
    sessions, identity, _ = task_context
    delivered = []
    monkeypatch.setattr(tasks.review_pull_request, "delay", delivered.append)
    with sessions() as db:
        assert tasks.publish_review(db, identity)
        assert not tasks.publish_review(db, identity)
        db.get(Review, identity).dispatch_after = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    tasks.recover_reviews.run()
    assert delivered == [str(identity), str(identity)]


def test_t020_revoked_access_never_reserves(pipeline):
    from app.models import GitHubConnection, ConnectionStatus
    sessions, identity, state = pipeline
    with sessions() as db:
        db.scalar(select(GitHubConnection)).status = ConnectionStatus.DISCONNECTED
        db.commit()
    with pytest.raises(RuntimeError, match="Reconnect"):
        tasks.review_pull_request.run(str(identity))
    assert not state["ai_calls"]
    with sessions() as db:
        assert db.query(AIReviewAttempt).count() == 0


def test_t021_secret_protection_with_usage_accounting(pipeline):
    sessions, identity, state = pipeline
    secret = "ghp_" + "S" * 36
    state["metadata"]["body"] = secret
    state["output"]["summary"] = secret
    tasks.review_pull_request.run(str(identity))
    assert secret not in state["ai_calls"][0].content.decode()
    with sessions() as db:
        assert secret not in db.get(Review, identity).summary
        assert db.get(AIReviewAttempt, identity).released_at is not None


def test_t025_safe_logging(webhook_context, monkeypatch, caplog):
    import logging
    caplog.set_level(logging.INFO)
    secret = b"SENSITIVE-RAW-PAYLOAD"
    monkeypatch.setenv("GITHUB_WEBHOOK_MAX_BODY_BYTES", "1")
    assert send(webhook_context, body=secret).status_code == 413
    assert "Oversized webhook" in caplog.text and secret.decode() not in caplog.text


@pytest.mark.parametrize("name", ["GITHUB_WEBHOOK_MAX_BODY_BYTES", "AI_REVIEW_QUOTA_LIMIT",
                                  "AI_REVIEW_QUOTA_WINDOW_SECONDS", "AI_REVIEW_MAX_CONCURRENT"])
@pytest.mark.parametrize("value", ["0", "-1", "bad", "2147483648"])
def test_invalid_config_fails_closed(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match="configuration is invalid"):
        get_review_protection_settings()


@pytest.fixture
def postgres_sessions():
    # Explicit opt-in; fixed existing disposable test address, never environment DATABASE_URL.
    if os.getenv("REVIEWPILOT_SECURITY_POSTGRES") != "1":
        pytest.skip("Blocked: opt-in disposable PostgreSQL at localhost:55432 is unavailable")
    schema = "sec004_" + uuid4().hex
    url = "postgresql+psycopg://test:test@127.0.0.1:55432/reviewpilot_test"
    admin = create_engine(url)
    with admin.begin() as db:
        db.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    Base.metadata.create_all(engine)
    yield sessionmaker(engine, expire_on_commit=False)
    engine.dispose()
    with admin.begin() as db:
        db.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    admin.dispose()


def race_reservations(sessions, identities, owner=789):
    barrier = Barrier(len(identities))
    def work(identity):
        barrier.wait(timeout=10)
        try:
            reserve(sessions, identity, owner)
            return True
        except ReviewProcessingError:
            return False
    with ThreadPoolExecutor(max_workers=len(identities)) as pool:
        return list(pool.map(work, identities))


def seed_reviews(sessions, count):
    from app.models import Repository, PullRequest
    with sessions() as db:
        repo = Repository(github_repository_id=10, name="project", full_name="owner/project",
                          owner_login="owner", github_url="https://github.com/owner/project")
        pr = PullRequest(repository=repo, number=7, base_branch="main", head_branch="feature",
                         head_sha="a" * 40, github_url="https://github.com/owner/project/pull/7")
        rows = [Review(pull_request=pr, commit_sha="a" * 40, status=ReviewStatus.RUNNING) for _ in range(count)]
        db.add_all(rows)
        db.commit()
        return [row.id for row in rows]


def test_t014_postgres_last_quota_slot(postgres_sessions, monkeypatch):
    monkeypatch.setenv("AI_REVIEW_QUOTA_LIMIT", "1")
    monkeypatch.setenv("AI_REVIEW_MAX_CONCURRENT", "8")
    identities = seed_reviews(postgres_sessions, 8)
    assert sum(race_reservations(postgres_sessions, identities)) == 1


def test_t016_postgres_concurrent_limit(postgres_sessions, monkeypatch):
    monkeypatch.setenv("AI_REVIEW_MAX_CONCURRENT", "1")
    identities = seed_reviews(postgres_sessions, 8)
    assert sum(race_reservations(postgres_sessions, identities)) == 1


def test_t015_postgres_duplicate_reviews_and_paid_claim(postgres_sessions, intake_github):
    with postgres_sessions() as db:
        monitor(db)
    barrier = Barrier(8)
    def ingest(index):
        barrier.wait(timeout=10)
        with postgres_sessions() as db:
            return ingest_pull_request(db, PullRequestWebhook.model_validate(PAYLOAD), f"delivery-{index}")["review_id"]
    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(ingest, range(8)))
    assert len(set(ids)) == 1
    from uuid import UUID
    identity = UUID(ids[0])
    with postgres_sessions() as db:
        assert db.query(Review).count() == 1
        db.get(Review, identity).status = ReviewStatus.RUNNING
        db.commit()
    assert sum(race_reservations(postgres_sessions, [identity] * 8)) == 1


def test_sqlite_real_transactions_last_slot(quota_context, monkeypatch):
    sessions, identity = quota_context
    monkeypatch.setenv("AI_REVIEW_QUOTA_LIMIT", "1")
    identities = [identity] + [extra_review(sessions, identity) for _ in range(7)]
    assert sum(race_reservations(sessions, identities)) == 1


def test_denied_duplicate_cannot_release_another_invocation(pipeline):
    sessions, identity, state = pipeline
    with sessions() as db:
        db.get(Review, identity).status = ReviewStatus.RUNNING
        db.commit()
    reserve(sessions, identity)
    with sessions() as db:
        db.get(Review, identity).status = ReviewStatus.QUEUED
        db.commit()
    with pytest.raises(RuntimeError, match="already attempted"):
        tasks.review_pull_request.run(str(identity))
    with sessions() as db:
        assert db.get(AIReviewAttempt, identity).released_at is None
    assert not state["ai_calls"]


def test_fixed_window_reset_retains_attempt_identity(quota_context, monkeypatch):
    from sqlalchemy import func
    sessions, identity = quota_context
    monkeypatch.setenv("AI_REVIEW_QUOTA_LIMIT", "1")
    monkeypatch.setenv("AI_REVIEW_QUOTA_WINDOW_SECONDS", "86400")
    reserve(sessions, identity)
    with sessions() as db:
        now = db.scalar(select(func.now())).replace(tzinfo=timezone.utc)
        start = datetime.fromtimestamp(int(now.timestamp()) // 86400 * 86400, timezone.utc)
        row = db.get(AIReviewAttempt, identity)
        row.attempted_at = start - timedelta(seconds=1)
        row.expires_at = start - timedelta(seconds=1)
        db.commit()
    reserve(sessions, extra_review(sessions, identity))
    with pytest.raises(ReviewProcessingError, match="already attempted"):
        reserve(sessions, identity)


def test_t023_two_users_share_the_same_paid_budget(pipeline, monkeypatch):
    from app.models import GitHubConnection, MonitoredRepository, User, ConnectionStatus
    sessions, identity, state = pipeline
    monkeypatch.setenv("AI_REVIEW_QUOTA_LIMIT", "1")
    tasks.review_pull_request.run(str(identity))
    other = extra_review(sessions, identity)
    with sessions() as db:
        first = db.scalar(select(GitHubConnection))
        user = User(email="second@example.com")
        second = GitHubConnection(user=user, github_user_id=2, github_login="owner",
                                  installation_id=789, encrypted_user_credentials=first.encrypted_user_credentials)
        row = db.get(Review, other)
        row.commit_sha = "a" * 40
        row.status = ReviewStatus.QUEUED
        db.add(MonitoredRepository(user=user, github_connection=second, repository=row.pull_request.repository))
        first.status = ConnectionStatus.DISCONNECTED
        db.commit()
    with pytest.raises(RuntimeError, match="quota exceeded"):
        tasks.review_pull_request.run(str(other))
    assert len(state["ai_calls"]) == 1
    with sessions() as db:
        assert db.get(Review, other).error_code == "quota"
        assert db.query(AIReviewAttempt).count() == 1


def test_t025_quota_storage_outage_fails_closed_and_logs_safely(pipeline, caplog):
    from sqlalchemy import event
    import logging
    sessions, identity, state = pipeline
    caplog.set_level(logging.INFO)
    engine = sessions.kw["bind"]
    secret = "SYNTHETIC-PRIVATE-SQL-PAYLOAD"
    def fail_quota(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO ai_quota_owners"):
            raise RuntimeError(secret)
    event.listen(engine, "before_cursor_execute", fail_quota)
    try:
        with pytest.raises(RuntimeError) as error:
            tasks.review_pull_request.run(str(identity))
    finally:
        event.remove(engine, "before_cursor_execute", fail_quota)
    assert secret not in str(error.value) + caplog.text
    assert "Review failed review_id=" in caplog.text
    assert not state["ai_calls"]
    with sessions() as db:
        assert db.query(AIReviewAttempt).count() == 0
        assert db.get(Review, identity).status == ReviewStatus.FAILED


def test_real_transaction_duplicate_worker_claim(task_context):
    sessions, identity, processor = task_context
    barrier = Barrier(8)
    def work(_):
        barrier.wait(timeout=10)
        tasks.review_pull_request.run(str(identity))
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(work, range(8)))
    processor.assert_called_once()
    with sessions() as db:
        assert db.get(Review, identity).status == ReviewStatus.COMPLETED


def test_t019_fresh_engine_preserves_quota_and_attempts(quota_context, monkeypatch):
    sessions, identity = quota_context
    monkeypatch.setenv("AI_REVIEW_QUOTA_LIMIT", "1")
    reserve(sessions, identity)
    original_engine = sessions.kw["bind"]
    url = original_engine.url
    original_engine.dispose()
    fresh_engine = create_engine(url)
    fresh_sessions = sessionmaker(fresh_engine, expire_on_commit=False)
    try:
        with pytest.raises(ReviewProcessingError, match="already attempted"):
            reserve(fresh_sessions, identity)
        with pytest.raises(ReviewProcessingError, match="quota exceeded"):
            reserve(fresh_sessions, extra_review(fresh_sessions, identity))
    finally:
        fresh_engine.dispose()


def test_postgres_due_retry_has_single_worker_claim(postgres_sessions, monkeypatch):
    from unittest.mock import Mock
    from test_review_tasks import valid_outcome

    identity, = seed_reviews(postgres_sessions, 1)
    with postgres_sessions.begin() as db:
        row = db.get(Review, identity)
        row.status = ReviewStatus.QUEUED
        row.retry_at = tasks.clock(db) - timedelta(seconds=1)
    process = Mock(return_value=valid_outcome())
    monkeypatch.setattr(tasks, "SessionLocal", postgres_sessions)
    monkeypatch.setattr(tasks, "process_pull_request_review", process)
    barrier = Barrier(2)

    def run(_):
        barrier.wait(timeout=10)
        tasks.review_pull_request.run(str(identity))

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(run, range(2)))
    process.assert_called_once()
    with postgres_sessions() as db:
        assert db.get(Review, identity).status == ReviewStatus.COMPLETED


def test_postgres_webhook_and_reconciliation_share_semantic_admission(postgres_sessions, intake_github):
    with postgres_sessions() as db:
        monitor(db)
    payload = PullRequestWebhook.model_validate(PAYLOAD)
    barrier = Barrier(2)

    def ingest(reconciled):
        barrier.wait(timeout=10)
        with postgres_sessions() as db:
            return ingest_pull_request(db, payload, "scan" if reconciled else "webhook",
                                       reconciled=reconciled, verify_snapshot=lambda: True)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(ingest, (False, True)))
    assert sorted(result["status"] for result in results) == ["accepted", "ignored"]
    with postgres_sessions() as db:
        assert db.query(Review).count() == 1
