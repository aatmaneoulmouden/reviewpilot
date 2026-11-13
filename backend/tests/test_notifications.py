"""REQ-011 regressions using synthetic users, reviews and provider responses."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.auth.providers import ClerkProvider, InvalidToken, ProviderUnavailable
from app.config import AuthSettings
from app.governance.retention import database_now
from app.models import AuditEvent, MonitoredRepository, NotificationPreference, Review, ReviewEmail, ReviewStatus, User
from app.notifications import delivery, tasks
from app.notifications.outbox import commit_outcomes, record_outcome
from app.notifications.provider import Resend, Settings, Submission, message, settings as email_settings
from app.notifications.routes import PATH, router
from app.reviews import routes as reviews
from test_github import HEADERS, connect
from test_governance import add_pr, add_repo, migrated  # noqa: F401
from test_monitored_repositories import context, github_context, put, settings  # noqa: F401

CHOICES = dict(enabled=True, completed=True, partial=True, failed=True)
CONFIG = Settings("resend", "https://app.example.test", "sender@example.test", "synthetic-key", jitter=0)


class FakeProvider:
    idempotent = True

    def __init__(self, *results):
        self.results = list(results)
        self.calls = []

    def send(self, payload, key):
        self.calls.append((payload, key))
        return self.results.pop(0) if self.results else Submission("accepted", message_id=key)


@pytest.fixture
def subscriber(context, monkeypatch):
    client, db, _, _, _, service = context
    client.app.include_router(router)
    client.app.include_router(reviews.router)
    assert connect(context)[0].status_code == 200
    assert put(context, [10, 10]).status_code == 200
    assert client.put(PATH, headers=HEADERS, json=CHOICES | {"revision": 0}).status_code == 200
    monkeypatch.setenv("NOTIFICATION_EMAIL_PROVIDER", "resend")
    monkeypatch.setenv("NOTIFICATION_EMAIL_FROM", CONFIG.sender)
    monkeypatch.setenv("NOTIFICATION_APP_URL", CONFIG.base_url)
    monkeypatch.setenv("NOTIFICATION_RESEND_API_KEY", CONFIG.api_key)
    monkeypatch.setattr(delivery, "verified_email", lambda user: user.email)
    monkeypatch.setattr(delivery, "get_github_service", lambda: service)
    return db, db.scalar(select(User)), db.scalar(select(MonitoredRepository))


def add_intent(subscriber, status=ReviewStatus.COMPLETED):
    db, _, sub = subscriber
    _, review = add_pr(db, sub.repository, status=status)
    assert record_outcome(db, review, database_now(db)) == 1
    db.commit()
    return review, db.scalar(select(ReviewEmail).where(ReviewEmail.review_id == review.id))


def make_due(db, row):
    row.next_attempt_at = database_now(db) - timedelta(seconds=1)
    db.commit()


@pytest.mark.parametrize("status,event", [(ReviewStatus.COMPLETED, "completed"), (ReviewStatus.PARTIAL, "partial"),
                                          (ReviewStatus.FAILED, "failed"), (ReviewStatus.QUEUED, None),
                                          (ReviewStatus.RUNNING, None)])
def test_event_and_deduplication(subscriber, status, event):
    db, _, sub = subscriber
    _, review = add_pr(db, sub.repository, status=status)
    now = database_now(db)
    assert record_outcome(db, review, now) == bool(event)
    assert record_outcome(db, review, now) == 0
    assert list(db.scalars(select(ReviewEmail.event))) == ([event] if event else [])


def test_shared_recipient_and_attempt_identity(subscriber):
    db, user, sub = subscriber
    other = User(email="second@example.test")
    db.add(other)
    db.flush()
    db.add_all([MonitoredRepository(user_id=other.id, repository_id=sub.repository_id),
                NotificationPreference(user_id=other.id, revision=1, enabled=True, failed=False)])
    db.flush()
    pr, old = add_pr(db, sub.repository, status=ReviewStatus.FAILED)
    new = Review(pull_request_id=pr.id, commit_sha=old.commit_sha, retry_of_review_id=old.id,
                 status=ReviewStatus.COMPLETED, retry_connection_id=sub.github_connection_id,
                 quota_installation_id=789, base_commit_sha="b" * 40)
    db.add(new)
    db.flush()
    assert record_outcome(db, old, database_now(db)) == 1
    assert record_outcome(db, new, database_now(db)) == 2
    assert set(db.execute(select(ReviewEmail.review_id, ReviewEmail.user_id))) == {
        (old.id, user.id), (new.id, user.id), (new.id, other.id),
    }


def test_transaction_rollback_and_broker_failure(subscriber, monkeypatch):
    db, _, sub = subscriber
    _, review = add_pr(db, sub.repository, status=ReviewStatus.RUNNING)
    db.commit()
    review.status = ReviewStatus.COMPLETED
    assert record_outcome(db, review, database_now(db)) == 1
    db.rollback()
    assert review.status == ReviewStatus.RUNNING and not db.scalar(select(ReviewEmail))

    def broken(**_):
        raise ConnectionError("synthetic broker error")

    monkeypatch.setattr(tasks.dispatch_email, "apply_async", broken)
    review.status = ReviewStatus.COMPLETED
    commit_outcomes(db, [review], database_now(db))
    with Session(db.get_bind()) as fresh:
        identity = fresh.scalar(select(ReviewEmail.id))
        assert fresh.get(Review, review.id).status == ReviewStatus.COMPLETED
        assert delivery.due_ids(fresh) == [identity]
        assert delivery.due_ids(fresh) == []


def test_api_auth_revision_validation_persistence_and_isolation(subscriber, context):
    db, first, _ = subscriber
    client = context[0]
    assert client.get(PATH).status_code == 401
    assert client.put(PATH, json=CHOICES | {"revision": 1}).status_code == 401
    for invalid in ({"user_id": str(first.id)}, {"enabled": 1}):
        assert client.put(PATH, headers=HEADERS, json=CHOICES | {"revision": 1} | invalid).status_code == 422
    assert client.put(PATH, headers=HEADERS, json=CHOICES | {"revision": 0}).status_code == 409
    response = client.put(PATH, headers=HEADERS, json=CHOICES | {"revision": 1, "partial": False})
    assert response.status_code == 200 and response.json()["revision"] == 2
    assert response.headers["cache-control"] == "private, no-store"
    with Session(db.get_bind()) as restarted:
        assert restarted.get(NotificationPreference, first.id).partial is False
        assert len(list(restarted.scalars(select(AuditEvent).where(
            AuditEvent.action == "email_preferences_changed")))) == 2
    context[4].subject = "second"
    response = client.get(PATH, headers=HEADERS)
    assert response.json()["revision"] == 0 and not response.json()["enabled"]
    assert client.put(PATH, headers=HEADERS, json=CHOICES | {"revision": 0}).status_code == 200
    assert db.get(NotificationPreference, first.id, populate_existing=True).partial is False


@pytest.mark.parametrize("field,status", [("enabled", ReviewStatus.COMPLETED), ("completed", ReviewStatus.COMPLETED),
                                         ("partial", ReviewStatus.PARTIAL), ("failed", ReviewStatus.FAILED)])
def test_preferences_rechecked(subscriber, field, status, monkeypatch):
    db, user, _ = subscriber
    _, row = add_intent(subscriber, status)
    setattr(db.get(NotificationPreference, user.id), field, False)
    db.commit()
    provider = FakeProvider()
    monkeypatch.setattr(delivery, "provider_for", lambda _: provider)
    delivery.deliver(db, row.id)
    assert (row.state, row.reason, provider.calls) == ("suppressed", "subscription_or_preference", [])


@pytest.mark.parametrize("denial,reason", [("revoked", "missing_grant"), ("unverified", "email_unverified"),
                                          ("unsubscribed", "subscription_or_preference"),
                                          ("disabled", "provider_disabled"), ("deleted", "review_unavailable")])
def test_send_gate(subscriber, context, monkeypatch, denial, reason):
    db, _, sub = subscriber
    review, row = add_intent(subscriber)
    provider = FakeProvider()
    monkeypatch.setattr(delivery, "provider_for", lambda _: provider)
    if denial == "revoked":
        context[2][("GET", "/user/installations/789/repositories")] = (200, {"repositories": [], "total_count": 0})
    elif denial == "unverified":
        def invalid(_):
            raise InvalidToken()
        monkeypatch.setattr(delivery, "verified_email", invalid)
    elif denial == "unsubscribed":
        sub.is_active = False
    elif denial == "disabled":
        monkeypatch.delenv("NOTIFICATION_EMAIL_FROM")
    else:
        review.pull_request.reviews_purged_at = database_now(db)
    db.commit()
    delivery.deliver(db, row.id)
    assert (row.state, row.reason, provider.calls) == ("suppressed", reason, [])
    assert db.scalar(select(AuditEvent.reason).where(AuditEvent.correlation_id == row.id)) == reason


def test_success_duplicate_and_content(subscriber, monkeypatch, caplog):
    db, user, _ = subscriber
    review, row = add_intent(subscriber, ReviewStatus.PARTIAL)
    review.summary = "<script>synthetic-secret-and-raw-diff</script>"
    db.commit()
    provider = FakeProvider()
    monkeypatch.setattr(delivery, "provider_for", lambda _: provider)
    with caplog.at_level("INFO"):
        delivery.deliver(db, row.id)
        delivery.deliver(db, row.id)
    assert row.state == "accepted" and row.accepted_at and row.provider_message_id == str(row.id)
    assert row.payload_digest is None and row.attempt_count == len(provider.calls) == 1
    payload, key = provider.calls[0]
    assert key == str(row.id) and payload["to"] == [user.email]
    assert f"/reviews?review={review.id}" in payload["html"] and "Some review results" in payload["text"]
    assert not any(value in str(payload) + caplog.text for value in ("<script>", review.summary, "octocat/project"))
    assert user.email not in caplog.text and review.status == ReviewStatus.PARTIAL


def test_link_requires_current_access(subscriber, context):
    review, _ = add_intent(subscriber)
    client = context[0]
    url = f"/api/reviews/{review.id}"
    assert client.get(url).status_code == 401
    assert client.get(url, headers=HEADERS).status_code == 200
    context[2][("GET", "/user/installations/789/repositories")] = (200, {"repositories": [], "total_count": 0})
    assert client.get(url, headers=HEADERS).status_code == 404


@pytest.mark.parametrize("first,expected", [(Submission("failed", "provider_rejected"), "failed"),
                                           (Submission("retry", "provider_connection"), "failed"),
                                           (Submission("uncertain", "provider_transport"), "ambiguous")])
def test_terminal_delivery_does_not_change_review(subscriber, monkeypatch, first, expected):
    db, _, _ = subscriber
    review, row = add_intent(subscriber)
    monkeypatch.setenv("NOTIFICATION_MAX_ATTEMPTS", "1")
    provider = FakeProvider(first)
    monkeypatch.setattr(delivery, "provider_for", lambda _: provider)
    delivery.deliver(db, row.id)
    delivery.deliver(db, row.id)
    assert row.state == expected and row.attempt_count == len(provider.calls) == 1
    assert db.get(Review, review.id, populate_existing=True).status == ReviewStatus.COMPLETED


def test_idempotent_retry_and_provider_cooldown(subscriber, monkeypatch):
    db, _, _ = subscriber
    _, row = add_intent(subscriber)
    after = database_now(db) + timedelta(minutes=7)
    provider = FakeProvider(Submission("uncertain", "provider_unavailable", retry_after=after))
    monkeypatch.setattr(delivery, "provider_for", lambda _: provider)
    delivery.deliver(db, row.id)
    assert row.state == "pending" and row.next_attempt_at == after and row.possibly_accepted
    delivery.deliver(db, row.id)
    assert len(provider.calls) == 1
    make_due(db, row)
    delivery.deliver(db, row.id)
    assert row.state == "accepted" and provider.calls[0] == provider.calls[1]


@pytest.mark.parametrize("changed", [False, True])
def test_restart_with_stranded_submission(subscriber, monkeypatch, changed):
    db, _, _ = subscriber
    _, row = add_intent(subscriber)

    class CrashedProvider(FakeProvider):
        def send(self, payload, key):
            self.calls.append((payload, key))
            raise RuntimeError("lost worker")

    crashed = CrashedProvider()
    monkeypatch.setattr(delivery, "provider_for", lambda _: crashed)
    with pytest.raises(RuntimeError):
        delivery.deliver(db, row.id)
    db.rollback()
    db.refresh(row)
    assert row.state == "sending" and row.possibly_accepted
    make_due(db, row)
    provider = FakeProvider()
    monkeypatch.setattr(delivery, "provider_for", lambda _: provider)
    if changed:
        monkeypatch.setenv("NOTIFICATION_EMAIL_FROM", "changed@example.test")
    with Session(db.get_bind(), expire_on_commit=False) as restarted:
        delivery.deliver(restarted, row.id)
    db.refresh(row)
    assert row.state == ("ambiguous" if changed else "accepted")
    assert provider.calls == ([] if changed else crashed.calls)


@pytest.mark.parametrize("status,body,expected", [
    (200, {"id": str(uuid4())}, "accepted"), (200, {"id": "secret"}, "uncertain"),
    (429, {"message": "secret"}, "retry"), (503, {}, "uncertain"), (422, {}, "failed"),
    (409, {"name": "concurrent_idempotent_requests"}, "uncertain"), (409, {}, "ambiguous"),
])
def test_resend_adapter(status, body, expected):
    key = str(uuid4())

    def handler(request):
        assert request.url == "https://api.resend.com/emails"
        assert request.headers["Idempotency-Key"] == key
        assert request.headers["Authorization"] == "Bearer synthetic-key"
        return httpx.Response(status, json=body, headers={"Retry-After": "60"})

    payload = message(CONFIG, "recipient@example.test", uuid4(), "failed")
    result = Resend(CONFIG, httpx.MockTransport(handler)).send(payload, key)
    assert result.state == expected and "secret" not in repr(result)
    if status == 429:
        assert result.retry_after is not None


@pytest.mark.parametrize("status,verification,error", [(200, "verified", None), (200, "unverified", InvalidToken),
                                                       (404, None, InvalidToken), (503, None, ProviderUnavailable)])
def test_current_clerk_primary_email(status, verification, error):
    profile = {"id": "user_123", "primary_email_address_id": "primary", "email_addresses": [
        {"id": "secondary", "email_address": "secondary@example.test", "verification": {"status": "verified"}},
        {"id": "primary", "email_address": "current@example.test", "verification": {"status": verification}},
    ]}

    def handler(request):
        assert request.url.path == "/v1/users/user_123"
        return httpx.Response(status, json=profile)

    clerk = ClerkProvider(AuthSettings("clerk", "https://auth.example.test", "", 1, clerk_secret_key="synthetic"),
                          httpx.MockTransport(handler))
    if error:
        with pytest.raises(error):
            clerk.verified_primary_identity("user_123")
    else:
        assert clerk.verified_primary_identity("user_123").email == "current@example.test"


@pytest.mark.parametrize("origin", ["http://app.example", "https://app.example@other.example",
                                     "https://app.example/redirect", 'https://app.example/<script>'])
def test_invalid_origin_disables_provider(monkeypatch, origin):
    monkeypatch.setenv("NOTIFICATION_EMAIL_PROVIDER", "resend")
    monkeypatch.setenv("NOTIFICATION_EMAIL_FROM", CONFIG.sender)
    monkeypatch.setenv("NOTIFICATION_RESEND_API_KEY", CONFIG.api_key)
    monkeypatch.setenv("NOTIFICATION_APP_URL", origin)
    assert email_settings() is None


def test_postgres_concurrent_claim_and_deletion(migrated, monkeypatch):
    engine, legacy_review, _ = migrated
    monkeypatch.setattr(delivery, "settings", lambda: CONFIG)
    monkeypatch.setattr("app.notifications.outbox.settings", lambda: CONFIG)
    monkeypatch.setattr(delivery, "verified_email", lambda user: user.email)
    monkeypatch.setattr(delivery, "has_grant", lambda *_: True)
    entered, release = Event(), Event()

    class BlockedProvider(FakeProvider):
        def send(self, payload, key):
            entered.set()
            assert release.wait(5)
            return super().send(payload, key)

    provider = BlockedProvider()
    monkeypatch.setattr(delivery, "provider_for", lambda _: provider)
    with Session(engine, expire_on_commit=False) as db:
        assert db.get(Review, legacy_review).summary == "Legacy synthetic report"
        repo = add_repo(db, 997)
        _, review = add_pr(db, repo)
        user = User(email="synthetic@example.test")
        db.add(user)
        db.flush()
        db.add_all([NotificationPreference(user_id=user.id, revision=1, enabled=True),
                    MonitoredRepository(user_id=user.id, repository_id=repo.id)])
        db.flush()
        assert record_outcome(db, review, database_now(db)) == 1
        assert record_outcome(db, review, database_now(db)) == 0
        db.commit()
        identity = db.scalar(select(ReviewEmail.id))

        def run():
            with Session(engine, expire_on_commit=False) as worker:
                delivery.deliver(worker, identity)

        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(run)
            try:
                assert entered.wait(5)
                second = pool.submit(run)
            finally:
                release.set()
            first.result(timeout=5)
            second.result(timeout=5)
        assert len(provider.calls) == 1
        db.execute(delete(Review).where(Review.id == review.id))
        db.commit()
        assert not db.get(ReviewEmail, identity)


def test_real_redis_dispatch_recovers_after_broker_unavailable(migrated, monkeypatch):
    from kombu import Connection
    from sqlalchemy.orm import sessionmaker
    from app.celery_app import celery_app
    from app.notifications import outbox

    engine, _, _ = migrated
    queue = "req011_" + uuid4().hex
    monkeypatch.setattr(outbox, "settings", lambda: CONFIG)
    monkeypatch.setattr(delivery, "settings", lambda: CONFIG)
    monkeypatch.setattr(delivery, "verified_email", lambda user: user.email)
    monkeypatch.setattr(delivery, "has_grant", lambda *_: True)
    provider = FakeProvider()
    monkeypatch.setattr(delivery, "provider_for", lambda _: provider)
    monkeypatch.setattr(tasks, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))
    publish = tasks.dispatch_email.apply_async

    def unavailable(**kwargs):
        with Connection("redis://127.0.0.1:1/0", connect_timeout=1) as broker:
            publish(connection=broker, retry=False, **kwargs)

    monkeypatch.setattr(tasks.dispatch_email, "apply_async", unavailable)
    with Session(engine, expire_on_commit=False) as db:
        _, review = add_pr(db, add_repo(db, 998), status=ReviewStatus.RUNNING)
        user = User(email="redis-test@example.test")
        db.add(user)
        db.flush()
        db.add_all([NotificationPreference(user_id=user.id, revision=1, enabled=True),
                    MonitoredRepository(user_id=user.id, repository_id=review.pull_request.repository_id)])
        db.commit()
        review.status = ReviewStatus.COMPLETED
        commit_outcomes(db, [review], database_now(db))
        row = db.scalar(select(ReviewEmail).where(ReviewEmail.review_id == review.id))
        assert row.state == "pending" and not provider.calls
        original_send = tasks.deliver_email.apply_async
        with Connection("redis://127.0.0.1:56379/0", connect_timeout=2) as broker:
            with broker.channel() as channel:
                def send(**kwargs):
                    original_send(connection=broker, queue=queue, retry=False, **kwargs)

                monkeypatch.setattr(tasks.deliver_email, "apply_async", send)
                try:
                    tasks.dispatch_email.run()
                    envelope = channel.basic_get(queue)
                    assert envelope is not None and envelope.headers["task"] == tasks.deliver_email.name
                    args, kwargs, _ = envelope.decode()
                    assert args == [str(row.id)]
                    tasks.deliver_email.run(*args, **kwargs)
                    tasks.deliver_email.run(*args, **kwargs)
                    envelope.ack()
                finally:
                    channel.queue_delete(queue)
        db.refresh(row)
        assert row.state == "accepted" and len(provider.calls) == 1
        assert celery_app.conf.task_routes["app.notifications.tasks.*"]["queue"] == "notifications"
