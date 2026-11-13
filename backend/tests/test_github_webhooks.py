"""Signed webhook ingestion against isolated SQLite; no Clerk, GitHub, or Neon."""

import copy
import hashlib
import hmac
import json
from unittest.mock import Mock
from uuid import UUID

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.auth import get_current_user
from app.database import Base, get_db
from app.main import app
from app.models import GitHubConnection, MonitoredRepository, PullRequest, PullRequestStatus, Repository, Review, ReviewStatus, User
from app.webhooks import service
from app.webhooks import routes
from app.github.schemas import RepositoryResponse

PATH = "/api/webhooks/github"
SECRET = "test-webhook-secret"
PAYLOAD = {
    "action": "opened", "number": 7,
    "repository": {"id": 10, "name": "project", "full_name": "owner/project",
                   "owner": {"login": "owner"}, "html_url": "https://github.com/owner/project",
                   "default_branch": "main", "private": True, "language": "Python"},
    "pull_request": {"number": 7, "title": "Add feature", "state": "open", "merged": False,
                     "base": {"ref": "main"}, "head": {"ref": "feature", "sha": "a" * 40},
                     "html_url": "https://github.com/owner/project/pull/7"},
}


@pytest.fixture
def intake_github(monkeypatch):
    """Mock only external GitHub authorization/metadata for signed intake tests."""
    github = Mock()
    def repositories(db, client, connection, requested, token):
        assert client is github and token == f"token-{connection.github_user_id}"
        return {id_: RepositoryResponse.model_validate({
            **PAYLOAD["repository"], "id": id_, "owner_login": "owner", "archived": False, "disabled": False,
        }) for id_ in requested}
    monkeypatch.setattr(service.github_routes, "get_github_service", lambda: github)
    monkeypatch.setattr(service, "user_token", lambda db, client, connection: f"token-{connection.github_user_id}")
    monkeypatch.setattr(service, "accessible_repositories", repositories)
    return github


@pytest.fixture
def context(monkeypatch, intake_github):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", SECRET)
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setattr(routes.review_pull_request, "delay", Mock())
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as db:
        def database():
            yield db

        def forbidden_auth():
            pytest.fail("Webhook must not use Clerk authentication")

        previous = app.dependency_overrides.copy()
        app.dependency_overrides[get_db] = database
        app.dependency_overrides[get_current_user] = forbidden_auth
        with TestClient(app) as client:
            yield client, db
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)
    engine.dispose()


def monitor(db, active=True, github_id=10):
    repo = Repository(github_repository_id=github_id, name="old", full_name=f"owner/old{github_id}",
                      owner_login="owner", github_url="https://github.com/owner/old")
    user = User(email=f"member{github_id}@example.com")
    connection = GitHubConnection(user=user, github_user_id=github_id, github_login="owner",
                                  installation_id=789, encrypted_user_credentials="unused-by-intake")
    db.add(MonitoredRepository(repository=repo, user=user, github_connection=connection, is_active=active))
    db.commit()
    return repo


def send(context, payload=None, github_event="pull_request", delivery="delivery-1", headers=None, body=None):
    if body is None:
        body = json.dumps(PAYLOAD if payload is None else payload).encode()
    signed_headers = {"X-GitHub-Event": github_event, "X-GitHub-Delivery": delivery,
                      "X-Hub-Signature-256": "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()}
    if headers is not None:
        signed_headers.update(headers)
    signed_headers = {key: value for key, value in signed_headers.items() if value is not None}
    return context[0].post(PATH, content=body, headers=signed_headers)


def assert_empty(db):
    assert list(db.scalars(select(PullRequest))) == []
    assert list(db.scalars(select(Review))) == []


def test_valid_signature_and_unmonitored_repository(context):
    response = send(context)
    assert response.status_code == 202
    assert response.json() == {"status": "ignored", "reason": "repository_not_monitored"}
    assert_empty(context[1])
    assert list(context[1].scalars(select(Repository))) == []


@pytest.mark.parametrize("signature", [None, "", "sha256=" + "0" * 64, "sha1=" + "a" * 40, "malformed"])
def test_invalid_or_missing_signature(context, signature):
    monitor(context[1])
    response = send(context, headers={"X-Hub-Signature-256": signature})
    assert response.status_code == 401
    assert SECRET not in response.text
    assert_empty(context[1])


def test_signature_uses_exact_body_bytes(context):
    body = json.dumps(PAYLOAD).encode()
    signature = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    assert send(context, body=body + b" ", headers={"X-Hub-Signature-256": signature}).status_code == 401
    assert send(context, body=body + b" ").status_code == 202


@pytest.mark.parametrize("github_event", ["ping", "push", "issues"])
def test_unsupported_event(context, github_event):
    response = send(context, payload={}, github_event=github_event)
    assert response.status_code == 202
    assert response.json()["reason"] == "unsupported_event"
    assert_empty(context[1])


@pytest.mark.parametrize("action", ["closed", "edited", "labeled", None, []])
def test_unsupported_action(context, action):
    response = send(context, payload={"action": action})
    assert response.status_code == 202
    assert response.json()["reason"] == "unsupported_action"
    assert_empty(context[1])


def test_inactive_monitoring_is_ignored(context):
    monitor(context[1], active=False)
    assert send(context).json()["reason"] == "repository_not_monitored"
    assert_empty(context[1])


def test_lookup_uses_github_id_not_repository_name(context):
    repo = monitor(context[1], github_id=20)
    repo.full_name = PAYLOAD["repository"]["full_name"]
    context[1].commit()
    assert send(context).json()["reason"] == "repository_not_monitored"
    assert_empty(context[1])


@pytest.mark.parametrize("action", ["opened", "synchronize", "reopened"])
def test_monitored_pr_and_queued_review_persistence(context, action):
    _, db = context
    repo = monitor(db)
    payload = copy.deepcopy(PAYLOAD)
    payload["action"] = action
    response = send(context, payload)
    assert response.status_code == 202 and response.json()["status"] == "accepted"
    db.expire_all()
    pr = db.scalar(select(PullRequest))
    review = db.scalar(select(Review))
    assert pr.repository_id == repo.id and pr.number == 7
    assert (pr.base_branch, pr.head_branch, pr.head_sha) == ("main", "feature", "a" * 40)
    assert pr.title == "Add feature" and pr.status == PullRequestStatus.OPEN
    assert pr.github_url == PAYLOAD["pull_request"]["html_url"]
    assert review.pull_request_id == pr.id and review.commit_sha == pr.head_sha
    assert review.status == ReviewStatus.QUEUED and review.github_delivery_id == "delivery-1"
    assert str(review.id) == response.json()["review_id"]
    assert review.started_at is None and review.completed_at is None
    assert repo.full_name == "owner/project" and repo.is_private and repo.language == "Python"
    routes.review_pull_request.delay.assert_called_once_with(str(review.id))


@pytest.mark.parametrize("second_delivery", ["delivery-1", "delivery-2"])
def test_duplicate_delivery_and_commit(context, second_delivery):
    monitor(context[1])
    first = send(context)
    second = send(context, delivery=second_delivery)
    assert second.status_code == 202 and second.json()["reason"] == "duplicate"
    assert second.json()["review_id"] == first.json()["review_id"]
    assert len(list(context[1].scalars(select(Review)))) == 1
    assert len(list(context[1].scalars(select(PullRequest)))) == 1


def test_synchronize_new_sha_and_old_delivery_replay(context):
    _, db = context
    monitor(db)
    send(context)
    payload = copy.deepcopy(PAYLOAD)
    payload["action"] = "synchronize"
    payload["pull_request"]["head"] = {"ref": "updated-feature", "sha": "b" * 40}
    payload["pull_request"]["base"]["ref"] = "develop"
    assert send(context, payload, delivery="delivery-2").json()["status"] == "accepted"
    assert send(context).json()["reason"] == "duplicate"
    db.expire_all()
    pr = db.scalar(select(PullRequest))
    assert pr.head_sha == "b" * 40 and pr.head_branch == "updated-feature" and pr.base_branch == "develop"
    reviews = list(db.scalars(select(Review)))
    assert len(reviews) == 2 and {r.commit_sha for r in reviews} == {"a" * 40, "b" * 40}
    assert all(r.status == ReviewStatus.QUEUED and r.pull_request_id == pr.id for r in reviews)


def test_reopened_same_current_sha_updates_pr_without_duplicate_review(context):
    db = context[1]
    monitor(db)
    send(context)
    pr = db.scalar(select(PullRequest))
    pr.status = PullRequestStatus.CLOSED
    db.commit()
    payload = copy.deepcopy(PAYLOAD)
    payload["action"] = "reopened"
    payload["pull_request"]["title"] = "Reopened feature"
    response = send(context, payload, delivery="reopened-delivery")
    assert response.status_code == 202 and response.json()["reason"] == "duplicate"
    db.expire_all()
    assert pr.status == PullRequestStatus.OPEN and pr.title == "Reopened feature"
    assert len(list(db.scalars(select(Review)))) == 1


def test_shared_monitoring_creates_only_one_review(context):
    db = context[1]
    repo = monitor(db)
    db.add(MonitoredRepository(repository=repo, user=User(email="another@example.com")))
    db.commit()
    assert send(context).json()["status"] == "accepted"
    assert len(list(db.scalars(select(Review)))) == 1


@pytest.mark.parametrize("state,merged,expected", [("closed", False, PullRequestStatus.CLOSED),
                                                  ("closed", True, PullRequestStatus.MERGED)])
def test_pr_status_mapping(context, state, merged, expected):
    monitor(context[1])
    payload = copy.deepcopy(PAYLOAD)
    payload["pull_request"].update(state=state, merged=merged)
    assert send(context, payload).status_code == 202
    assert context[1].scalar(select(PullRequest)).status == expected


@pytest.mark.parametrize("body", [b"invalid-json", b"[]", b'{"action":"opened"}'])
def test_malformed_payload(context, body):
    assert send(context, body=body).status_code == 400
    assert_empty(context[1])


@pytest.mark.parametrize("field", ["X-GitHub-Event", "X-GitHub-Delivery"])
def test_required_headers(context, field):
    assert send(context, headers={field: None}).status_code == 400


def test_missing_secret_fails_closed(context, monkeypatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "")
    assert send(context).status_code == 503
    assert_empty(context[1])


@pytest.mark.parametrize("duplicate", ["commit", "delivery"])
def test_database_constraints_prevent_duplicate_webhook_runs(context, duplicate):
    db = context[1]
    monitor(db)
    send(context)
    review = db.scalar(select(Review))
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(Review(pull_request_id=review.pull_request_id,
                      commit_sha=review.commit_sha if duplicate == "commit" else "b" * 40,
                      github_delivery_id="delivery-2" if duplicate == "commit" else review.github_delivery_id))
        db.flush()


def test_queue_failure_rolls_back_pr_and_repository(context, monkeypatch):
    db = context[1]
    repo = monitor(db)

    def fail_queue(*args):
        raise IntegrityError("test", {}, Exception("test"))

    monkeypatch.setattr(service, "queue_review", fail_queue)
    assert send(context).status_code == 503
    assert_empty(db)
    assert db.get(Repository, repo.id).name == "old"


def test_application_exposes_public_webhook():
    operation = app.openapi()["paths"][PATH]["post"]
    assert "202" in operation["responses"]
    assert not operation.get("security")


def test_webhook_dispatches_only_after_commit(context):
    db = context[1]
    monitor(db)
    commits = []
    event.listen(db, "after_commit", lambda session: commits.append(True))

    def assert_persisted(review_id):
        assert commits == [True, True]
        assert not db.new
        assert not db.dirty
        assert db.get(Review, UUID(review_id)).status == ReviewStatus.QUEUED

    routes.review_pull_request.delay.side_effect = assert_persisted
    assert send(context).status_code == 202
    routes.review_pull_request.delay.assert_called_once()


def test_dispatch_failure_keeps_review_and_redelivery_retries(context, monkeypatch):
    from app.reviews import tasks
    from datetime import timedelta
    db = context[1]
    monitor(db)
    dispatch = routes.review_pull_request.delay
    dispatch.side_effect = RuntimeError("redis://user:secret@example.com/0")
    response = send(context)
    assert response.status_code == 503 and "secret" not in response.text
    review = db.scalar(select(Review))
    assert review.status == ReviewStatus.QUEUED
    dispatch.side_effect = None
    assert send(context).status_code == 202
    assert dispatch.call_count == 1
    monkeypatch.setattr(tasks, "clock", lambda _: tasks.utc(review.retry_at) + timedelta(seconds=1))
    assert send(context).status_code == 202
    assert dispatch.call_count == 2
    assert len(list(db.scalars(select(Review)))) == 1


@pytest.mark.parametrize("status", [ReviewStatus.RUNNING, ReviewStatus.COMPLETED, ReviewStatus.FAILED])
def test_duplicate_nonqueued_review_is_not_dispatched(context, status):
    db = context[1]
    monitor(db)
    send(context)
    review = db.scalar(select(Review))
    review.status = status
    db.commit()
    routes.review_pull_request.delay.reset_mock()
    assert send(context).json()["reason"] == "duplicate"
    routes.review_pull_request.delay.assert_not_called()


def test_pending_cap_rejects_new_work_but_allows_duplicate_ack(context, monkeypatch):
    from copy import deepcopy

    monkeypatch.setenv("REVIEW_PENDING_PER_INSTALLATION", "1")
    db = context[1]
    monitor(db)
    assert send(context).status_code == 202
    assert send(context).json()["reason"] == "duplicate"
    payload = deepcopy(PAYLOAD)
    payload["pull_request"]["head"]["sha"] = "f" * 40
    rejected = send(context, payload, delivery="new-head")
    assert rejected.status_code == 429 and rejected.headers["Retry-After"] == "60"
    assert len(list(db.scalars(select(Review)))) == 1
    assert routes.review_pull_request.delay.call_count == 1


def test_governance_fence_blocks_webhook_and_reconciliation(context):
    from datetime import datetime, timezone

    from app.reviews.queue import purged_delivery_key
    from app.models import WebhookReviewDelivery
    from app.webhooks.schemas import PullRequestWebhook

    client, db = context
    repo = monitor(db)
    pr = PullRequest(repository_id=repo.id, number=7, base_branch="main", head_branch="feature",
                     head_sha="a" * 40, github_url="https://github.com/owner/project/pull/7",
                     reviews_purged_at=datetime.now(timezone.utc))
    db.add_all([pr, WebhookReviewDelivery(id=purged_delivery_key("old-delivery"), review_id=UUID(int=123))])
    db.commit()
    assert send((client, db), delivery="old-delivery").json()["reason"] == "duplicate"
    assert send((client, db), delivery="new-delivery").json()["reason"] == "review_history_deleted"
    replay = service.ingest_pull_request(db, PullRequestWebhook.model_validate(PAYLOAD), "reconciliation:synthetic",
                                         reconciled=True)
    assert replay["reason"] == "review_history_deleted"
    assert db.scalars(select(Review)).all() == []


def test_permission_event_is_scoped_and_replay_safe(context):
    from app.models import AuditEvent

    _, db = context
    repo = monitor(db)
    payload = {"action": "removed", "installation": {"id": 789}, "repositories_removed": [{"id": 10}]}
    delivery = "00000000-0000-4000-a000-000000000010"
    assert send(context, payload, "installation_repositories", delivery).status_code == 202
    assert send(context, payload, "installation_repositories", delivery).json()["reason"] == "duplicate"
    events = db.scalars(select(AuditEvent)).all()
    assert {row.action for row in events} == {"installation_changed", "repository_access_changed"}
    assert len(events) == 2 and all(row.correlation_id == UUID(delivery) for row in events)
    scoped = next(row for row in events if row.repository_id is not None)
    assert scoped.repository_id == repo.id and scoped.actor_type == "github" and scoped.reason == "removed"
