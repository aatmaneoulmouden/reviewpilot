"""Manual retries: real review rows, mocked external HTTP, and PostgreSQL races."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from threading import Barrier
from unittest.mock import Mock
from uuid import UUID, uuid4

from fastapi import HTTPException
import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.github import routes as github
from app.github.access import store_credentials
from app.github.service import GitHubService, UserCredentials
from app.models import (
    AIQuotaOwner, AIReviewAttempt, GitHubConnection, MonitoredRepository, Review, ReviewStatus, User,
)
from app.reviews import tasks
from app.reviews.retry import stage_retry
from app.reviews.results import ERRORS
from app.webhooks.schemas import PullRequestWebhook
from app.webhooks.service import ingest_pull_request
from test_github import HEADERS, INSTALLATION, REPOSITORY, connect, context as github_context, settings
from test_github_webhooks import PAYLOAD
from test_monitored_repositories import context as monitored_context
from test_review_inbox import context as inbox_context, seed
from test_review_processing import BASE, SHA, context, pipeline
from test_sec004 import postgres_sessions

PR = {"number": 1, "state": "open", "merged": False, "head": {"sha": "c" * 40},
      "base": {"sha": BASE, "repo": {"id": 10}}}
PR_PATH = ("GET", "/repos/octocat/project/pulls/1")


@pytest.fixture
def retry_context(inbox_context, monkeypatch):
    seed(inbox_context)
    client, db, responses, *_ = inbox_context
    failed = db.scalar(select(Review).where(Review.status == ReviewStatus.FAILED))
    for review in db.scalars(select(Review).where(Review.id != failed.id)):
        db.delete(review)
    failed.github_delivery_id = "failed-webhook"
    failed.error_code = "provider"
    db.commit()
    metadata = deepcopy(PR)
    responses[PR_PATH] = (200, metadata)
    dispatch = Mock()
    monkeypatch.setattr(tasks.review_pull_request, "delay", dispatch)
    return client, db, responses, failed, metadata, dispatch


def post(client, identity, *, headers=HEADERS):
    return client.post(f"/api/reviews/{identity}/retry", headers=headers)


@pytest.mark.parametrize("head", [SHA, PR["head"]["sha"]])
def test_t001_t013_t014_t016_t021_t022_accept_and_preserve_history(retry_context, head):
    client, db, _, failed, metadata, dispatch = retry_context
    metadata["head"]["sha"] = head
    before = (failed.status, failed.commit_sha, failed.created_at, failed.completed_at, failed.error_message)
    response = post(client, failed.id, headers=dict(HEADERS, **{"Idempotency-Key": "one"}))
    assert response.status_code == 202
    result = response.json()
    assert result == dict(review_id=result["review_id"], retry_of_review_id=str(failed.id),
                          status="Queued", trigger_source="manual_retry")
    child = db.get(Review, UUID(result["review_id"]))
    assert child.commit_sha == head and child.base_commit_sha == BASE and child.created_at
    assert child.github_delivery_id is None and child.quota_installation_id == 789
    db.refresh(failed)
    assert (failed.status, failed.commit_sha, failed.created_at, failed.completed_at, failed.error_message) == before
    assert db.query(AIReviewAttempt).count() == 0
    dispatch.assert_called_once_with(result["review_id"])
    for key in ("one", "different"):
        repeated = post(client, failed.id, headers=dict(HEADERS, **{"Idempotency-Key": key}))
        assert repeated.status_code == 200 and repeated.json() == result
    child.status = ReviewStatus.COMPLETED
    db.commit()
    replay = post(client, failed.id)
    assert replay.status_code == 200 and replay.json() == dict(result, status="Completed")
    assert db.query(Review).count() == 2
    dispatch.assert_called_once()
    reviews = {item["id"]: item for item in client.get("/api/reviews", headers=HEADERS).json()["reviews"]}
    assert reviews[result["review_id"]]["retry_of_review_id"] == str(failed.id)
    assert reviews[str(failed.id)]["trigger_source"] == "webhook"
    assert "internal-only" not in str(reviews)


@pytest.mark.parametrize(("state", "merged"), [("closed", True), ("closed", False)])
def test_t002_t003_closed_or_merged(retry_context, state, merged):
    client, db, _, failed, metadata, dispatch = retry_context
    metadata.update(state=state, merged=merged)
    result = post(client, failed.id)
    assert result.status_code == 409 and "closed or merged" in result.json()["detail"]
    assert db.query(Review).count() == 1 and not dispatch.called


@pytest.mark.parametrize("status", [ReviewStatus.COMPLETED, ReviewStatus.QUEUED, ReviewStatus.RUNNING])
def test_t004_t005_t006_only_terminal_failed_is_eligible(retry_context, status):
    client, db, responses, failed, _, dispatch = retry_context
    failed.status = status
    db.commit()
    responses.pop(PR_PATH)
    assert post(client, failed.id).status_code == 409
    assert db.query(Review).count() == 1 and not dispatch.called


@pytest.mark.parametrize("status", [ReviewStatus.QUEUED, ReviewStatus.RUNNING, ReviewStatus.COMPLETED])
def test_current_commit_already_reviewed(retry_context, status):
    client, db, _, failed, metadata, dispatch = retry_context
    db.add(Review(pull_request_id=failed.pull_request_id, commit_sha=metadata["head"]["sha"], status=status))
    db.commit()
    assert post(client, failed.id).status_code == 409
    assert db.query(Review).count() == 2 and not dispatch.called


def test_t007_t008_t009_authentication_and_nondisclosure(retry_context, inbox_context):
    client, db, _, failed, _, dispatch = retry_context
    assert post(client, failed.id, headers={}).status_code == 401
    missing = post(client, uuid4())
    inbox_context[4].subject = "other-user"
    forbidden = post(client, failed.id)
    assert missing.status_code == forbidden.status_code == 404
    assert missing.json() == forbidden.json()
    assert db.query(Review).count() == 1 and not dispatch.called


@pytest.mark.parametrize("case", ["revoked", "uninstalled", "unmonitored", "archived", "disabled", "deleted", "outage", "wrong_repo", "wrong_number", "missing_merge", "bad_sha"])
def test_t010_t011_t012_live_github_and_monitoring_checks(retry_context, case):
    client, db, responses, failed, metadata, dispatch = retry_context
    repo_listing = ("GET", "/user/installations/789/repositories")
    expected = 404
    if case == "revoked":
        responses[repo_listing] = (200, {"repositories": [], "total_count": 0})
    elif case == "uninstalled":
        responses[("GET", "/app/installations/789")] = (404, {})
    elif case == "unmonitored":
        db.scalar(select(MonitoredRepository)).is_active = False
        db.commit()
    elif case in {"archived", "disabled"}:
        responses[repo_listing] = (200, {"repositories": [dict(REPOSITORY, **{case: True})], "total_count": 1})
    elif case == "deleted":
        responses[PR_PATH] = (404, {})
    else:
        expected = 503
        if case == "outage":
            responses[PR_PATH] = (503, {"secret": "private-upstream"})
        elif case == "wrong_repo":
            metadata["base"]["repo"]["id"] = 20
        elif case == "wrong_number":
            metadata["number"] = 2
        elif case == "missing_merge":
            del metadata["merged"]
        else:
            metadata["head"]["sha"] = "feature"
    result = post(client, failed.id)
    assert result.status_code == expected and "private-upstream" not in result.text
    assert db.query(Review).count() == 1 and not dispatch.called


@pytest.mark.parametrize("code", ["quota", "concurrency"])
def test_t018_t019_reuses_installation_limits(retry_context, monkeypatch, code):
    client, db, _, failed, _, dispatch = retry_context
    now = datetime.now(timezone.utc)
    db.add(AIQuotaOwner(installation_id=789))
    db.flush()
    db.add(AIReviewAttempt(review_id=failed.id, installation_id=789, attempted_at=now,
                           expires_at=now + timedelta(minutes=10), released_at=now if code == "quota" else None))
    db.commit()
    name = "AI_REVIEW_QUOTA_LIMIT" if code == "quota" else "AI_REVIEW_MAX_CONCURRENT"
    monkeypatch.setenv(name, "1")
    result = post(client, failed.id)
    assert result.status_code == 429 and result.json()["detail"] == ERRORS[code]
    assert db.query(Review).count() == 1 and not dispatch.called


def test_t020_broker_failure_retains_one_recoverable_attempt(retry_context, monkeypatch):
    client, db, _, failed, _, dispatch = retry_context
    dispatch.side_effect = OSError("private-broker-details")
    result = post(client, failed.id)
    assert result.status_code == 503 and "retry was saved" in result.json()["detail"]
    child = db.scalar(select(Review).where(Review.retry_of_review_id == failed.id))
    assert child.status == ReviewStatus.QUEUED and child.dispatch_after == child.retry_at
    retry_at = tasks.utc(child.retry_at)
    monkeypatch.setattr(tasks, "clock", lambda _: retry_at + timedelta(seconds=1))
    dispatch.side_effect = None
    monkeypatch.setattr(tasks, "SessionLocal", sessionmaker(db.bind))
    tasks.recover_reviews.run()
    assert dispatch.call_count == 2 and dispatch.call_args.args == (str(child.id),)
    assert post(client, failed.id).json()["review_id"] == str(child.id)
    assert db.query(Review).count() == 2
    assert dispatch.call_count == 2


def worker_retry(pipeline):
    sessions, parent_id, state = pipeline
    state["metadata"].update(state="open", merged=False)
    with sessions.begin() as db:
        parent = db.get(Review, parent_id)
        parent.status = ReviewStatus.FAILED
        user_id = db.scalar(select(User.id))
        child, _ = stage_retry(db, user_id, parent_id, github.get_github_service)
        return sessions, parent_id, child.id, state


@pytest.mark.parametrize("change", ["head", "base", "state", "access"])
def test_t023_worker_fails_closed_if_admission_snapshot_or_access_changes(pipeline, change):
    sessions, _, child, state = worker_retry(pipeline)
    if change in ("head", "base"):
        state["metadata"][change]["sha"] = "c" * 40
    elif change == "state":
        state["metadata"]["state"] = "closed"
    else:
        with sessions.begin() as db:
            db.scalar(select(MonitoredRepository)).is_active = False
    with pytest.raises(RuntimeError):
        tasks.review_pull_request.run(str(child))
    assert not state["ai_calls"]
    with sessions() as db:
        assert db.get(Review, child).error_code == ("authorization" if change == "access" else "snapshot")
        assert db.get(AIReviewAttempt, child) is None


def test_t024_t025_worker_screens_and_charges_only_the_new_attempt(pipeline, monkeypatch):
    sessions, original, state = pipeline
    state["timeout"] = True
    with pytest.raises(RuntimeError):
        tasks.review_pull_request.run(str(original))
    state["timeout"] = False
    state["metadata"]["body"] = "ghp_" + "Z" * 36
    state["output"]["summary"] = "ghp_" + "X" * 36
    sessions, _, child, state = worker_retry(pipeline)
    tasks.review_pull_request.run(str(child))
    tasks.review_pull_request.run(str(child))
    assert len(state["ai_calls"]) == 2
    sent = json.loads(state["ai_calls"][-1].content)
    assert "Z" * 36 not in sent["input"]
    with sessions() as db:
        review = db.get(Review, child)
        assert review.status == ReviewStatus.COMPLETED and "X" * 36 not in review.summary
        assert review.analysis_provenance["base_sha"] == BASE
        assert review.analysis_provenance["prompt_version"] == "review-diff-v2"
        assert review.analysis_provenance["finding_schema_version"] == 2
        assert review.findings[0].evidence and review.findings[0].impact
        assert review.retry_of_review_id == original
        assert db.get(Review, original).status == ReviewStatus.FAILED
        assert db.get(AIReviewAttempt, original).released_at is not None
        assert db.get(AIReviewAttempt, child).released_at is not None
        assert db.query(AIReviewAttempt).count() == 2


@pytest.mark.parametrize("race", ["same_parent", "different_parents", "webhook", "last_slot"])
def test_t015_t017_t026_postgres_admission_races(postgres_sessions, settings, monkeypatch, race):
    sessions = postgres_sessions

    def handler(request):
        path = request.url.path
        if path.startswith("/app/installations/"):
            return httpx.Response(200, json=INSTALLATION)
        if path.startswith("/user/installations/"):
            return httpx.Response(200, json={"repositories": [REPOSITORY], "total_count": 1})
        assert path in ("/repos/octocat/project/pulls/7", "/repos/octocat/project/pulls/8")
        return httpx.Response(200, json=dict(PR, number=int(path[-1])))

    service = GitHubService(settings, httpx.MockTransport(handler))
    payload = deepcopy(PAYLOAD)
    with sessions.begin() as db:
        from app.models import Repository
        repo = Repository(github_repository_id=10, name="project", full_name="owner/project",
                          owner_login="owner", github_url="https://github.com/owner/project")
        users = []
        for index in range(2):
            user = User(email=f"user{index}@example.test")
            connection = GitHubConnection(user=user, github_user_id=index + 1, github_login="owner", installation_id=789)
            store_credentials(connection, service, UserCredentials(access_token="user-token"))
            db.add(MonitoredRepository(repository=repo, user=user, github_connection=connection))
            users.append(user)
        db.flush()
        user_ids = [user.id for user in users]
    with sessions() as db:
        first = UUID(ingest_pull_request(db, PullRequestWebhook.model_validate(payload), "initial", github=service)["review_id"])
        first_row = db.get(Review, first)
        first_row.status = ReviewStatus.FAILED
        second_row = Review(pull_request_id=first_row.pull_request_id, commit_sha=BASE, status=ReviewStatus.FAILED)
        db.add(second_row)
        db.commit()
        second = second_row.id
        if race == "last_slot":
            other = deepcopy(payload)
            other["number"] = other["pull_request"]["number"] = 8
            second = UUID(ingest_pull_request(db, PullRequestWebhook.model_validate(other), "other-pr", github=service)["review_id"])
            db.get(Review, second).status = ReviewStatus.FAILED
            db.commit()
            monkeypatch.setenv("AI_REVIEW_MAX_CONCURRENT", "1")
    payload["action"] = "synchronize"
    payload["pull_request"]["head"]["sha"] = PR["head"]["sha"]
    barrier = Barrier(2, timeout=10)

    def concurrent(index):
        with sessions() as db:
            barrier.wait()
            if race == "webhook" and index:
                return ingest_pull_request(db, PullRequestWebhook.model_validate(payload), "synchronize", github=service)["status"]
            try:
                _, created = stage_retry(db, user_ids[index], first if not index or race == "same_parent" else second,
                                         lambda: service)
                db.commit()
                return 202 if created else 200
            except HTTPException as exc:
                db.rollback()
                return exc.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        first_result, second_result = pool.map(concurrent, range(2))
    if race == "webhook":
        assert (first_result, second_result) in {(202, "ignored"), (409, "accepted")}
    else:
        assert {first_result, second_result} == {202, {"same_parent": 200, "different_parents": 409, "last_slot": 429}[race]}
    with sessions() as db:
        rows = list(db.scalars(select(Review).where(Review.commit_sha == PR["head"]["sha"])))
        assert len(rows) == 1 and rows[0].status == ReviewStatus.QUEUED
        assert db.query(AIReviewAttempt).count() == 0


def test_dead_letter_resolution_retains_failure_and_records_actor(retry_context):
    client, db, _, failed, _, _ = retry_context
    failure = {"id": str(failed.id), "stage": "provider", "category": "ambiguous", "code": "provider",
               "disposition": "manual_retry_requires_live_authorization"}
    failed.recovery = {"dead_letter": failure}
    db.commit()
    denied = post(client, failed.id, headers={})
    assert denied.status_code == 401
    assert failed.recovery["dead_letter"] == failure
    accepted = post(client, failed.id)
    assert accepted.status_code == 202
    child_id = accepted.json()["review_id"]
    db.refresh(failed)
    resolved = failed.recovery["dead_letter"]
    assert resolved["category"] == "ambiguous" and resolved["code"] == "provider"
    assert resolved["disposition"] == "manual_retry_admitted"
    assert resolved["recovery_review_id"] == child_id and resolved["resolved_at"]
    assert UUID(resolved["recovery_actor_id"]) == db.scalar(select(User.id))
    assert post(client, failed.id).json()["review_id"] == child_id
    db.refresh(failed)
    assert failed.status == ReviewStatus.FAILED and failed.recovery["dead_letter"] == resolved
