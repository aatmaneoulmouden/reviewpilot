"""REQ-009 workflow checks. GitHub and the provider are synthetic in all tests."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import os
from pathlib import Path
import subprocess
import sys
from threading import Barrier, Event
from uuid import uuid4

from fastapi import HTTPException, Response
import httpx
import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.github import routes as github_routes
from app.github.access import store_credentials
from app.github.service import GitHubError, GitHubService, UserCredentials
from app.models import AIReviewAttempt, GitHubConnection, MonitoredRepository, PullRequest, Repository, Review, ReviewStatus, ReviewVersion, User
from app.repositories.policy import changed_languages, matches_branch
from app.repositories.routes import put_policy
from app.repositories.schemas import MonitoringPolicy
from app.reviews import service as worker, tasks
from app.reviews.reconciliation import reconcile
from app.reviews.retry import stage_retry
from app.webhooks.routes import review_pull_request
from test_github import HEADERS, INSTALLATION, REPOSITORY, connect, context as github_context, settings
from test_github_webhooks import PAYLOAD, context as webhook_context, intake_github, monitor, send
from test_manual_retry import inbox_context, post, retry_context
from test_monitored_repositories import context as monitored_context, put
from test_review_processing import BASE, SHA, context, pipeline
from test_sec004 import postgres_sessions

PATH = "/api/repositories/10/monitoring-policy"
POSTGRES = "postgresql+psycopg://test:test@127.0.0.1:55432/reviewpilot_test"
PATCH = "@@ -1 +1 @@\n-old\n+new"


@pytest.mark.parametrize(("rules", "ref", "expected"), [
    (None, "anything", True), (["main"], "main", True), (["main"], "develop", False),
    (["Main"], "main", False), (["release/*"], "release/2026/11", True),
    (["release/*"], "release", False), (["release/*"], "release-other/1", False),
])
def test_t001_t006_branch_matching(rules, ref, expected):
    assert matches_branch(rules, ref) is expected


@pytest.mark.parametrize("rules", [[], [""], ["main", "main"], ["*"], ["release/**"], ["bad branch"],
                                  ["bad..ref"], ["x.lock"], ["@{1}"], ["x\\y"], ["x" * 256]])
def test_t007_t027_invalid_rules(monitored_context, rules):
    client = monitored_context[0]
    result = client.put(PATH, headers=HEADERS, json={
        "enabled": True, "branches": rules, "languages": None, "version": str(uuid4()),
    })
    assert result.status_code == 422


def test_t010_t017_supported_text_files():
    def file(name, status="modified", **extra):
        return {"filename": name, "patch": PATCH, "status": status, **extra}

    assert changed_languages([
        file("test/test_module.PY"), file("src/renamed.tsx", "renamed", previous_filename="old.java"),
        file("removed.go", "removed"), file("generated/tool.js"),
    ]) == {"Python", "TypeScript", "Go", "JavaScript"}
    assert changed_languages([
        {"filename": "binary.py"}, {"filename": "mode-change.java", "patch": ""},
        file("README.md"), file("Makefile"), file("config.yaml"), file("unknown.ext"),
        file("file.txt", "renamed", previous_filename="old.py"),
    ]) == set()


def test_t018_t019_t024_t025_t027_t029_t030_policy_api(monitored_context):
    client, db, responses, _, provider, _ = monitored_context
    assert client.get(PATH).status_code == 401
    connect(monitored_context)
    assert client.get(PATH, headers=HEADERS).status_code == 404
    assert put(monitored_context, [10]).status_code == 200
    initial = client.get(PATH, headers=HEADERS).json()
    assert initial == {"enabled": True, "branches": None, "languages": None, "version": initial["version"]}
    first = {**initial, "enabled": False, "branches": ["main", "release/*"], "languages": ["Go"]}
    for invalid in ([], ["Rust"], ["Python", "Python"]):
        assert client.put(PATH, headers=HEADERS, json={**first, "languages": invalid}).status_code == 422
    saved = client.put(PATH, headers=HEADERS, json=first)
    assert saved.status_code == 200 and saved.headers["cache-control"] == "no-store"
    assert saved.json() == {**first, "version": saved.json()["version"]}
    assert saved.json()["version"] != initial["version"]
    with Session(db.bind) as fresh:
        policy, = fresh.scalars(select(MonitoredRepository))
        assert policy.branch_rules == first["branches"] and policy.language_rules == ["Go"]
        assert policy.is_active and not policy.policy_enabled
    assert client.put(PATH, headers=HEADERS, json=first).status_code == 409

    provider.subject = "second-user"
    assert client.get(PATH, headers=HEADERS).status_code == 404
    assert client.put(PATH, headers=HEADERS, json=saved.json()).status_code == 404
    assert connect(monitored_context)[0].status_code == 200
    assert put(monitored_context, [10]).status_code == 200
    own = client.get(PATH, headers=HEADERS).json()
    assert own["enabled"] and own["branches"] is None
    assert client.put(PATH, headers=HEADERS, json=saved.json()).status_code == 409
    assert client.put(PATH, headers=HEADERS, json={**own, "branches": ["develop"]}).status_code == 200
    provider.subject = "local-1"
    assert client.get(PATH, headers=HEADERS).json() == saved.json()
    responses[("GET", "/user/installations/789/repositories")] = (200, {"repositories": [], "total_count": 0})
    assert client.get(PATH, headers=HEADERS).status_code == 404
    assert client.put(PATH, headers=HEADERS, json=saved.json()).status_code == 404


def pr_payload(ref, head=SHA, *, edited=False):
    payload = deepcopy(PAYLOAD)
    payload["pull_request"]["base"] = {"ref": ref, "sha": BASE}
    payload["pull_request"]["head"] = {"ref": "main", "sha": head}
    payload["pull_request"]["updated_at"] = "2026-01-01T00:00:01Z"
    if edited:
        payload.update(action="edited", changes={"base": {"ref": {"from": "develop"}}})
    return payload


def test_t004_t008_t012_t013_t020_t023_t031_t035_webhook_shared_policies(webhook_context, intake_github):
    _, db = webhook_context
    repo = monitor(db)
    a = db.scalar(select(MonitoredRepository))
    a.branch_rules, a.language_rules = ["main"], ["Python"]
    user = User(email="second@example.test")
    connection = GitHubConnection(user=user, github_user_id=11, github_login="second",
                                  installation_id=789, encrypted_user_credentials="synthetic")
    b = MonitoredRepository(user=user, repository=repo, github_connection=connection,
                            branch_rules=["develop"], language_rules=["TypeScript"])
    db.add(b)
    db.commit()
    intake_github.monitoring_snapshot.return_value = (SHA, BASE, "develop", 1)
    intake_github.monitoring_files.return_value = [{"filename": "test.py", "patch": PATCH}]
    # Branch from B and language from A cannot be combined. Head is main and
    # the repository primary language is Python, neither decides eligibility.
    assert send(webhook_context, pr_payload("develop")).json()["reason"] == "language_excluded"
    assert db.query(Review).count() == db.query(AIReviewAttempt).count() == 0
    review_pull_request.delay.assert_not_called()

    # Retargeted, same head and base SHA, but a live target of main now matches A.
    intake_github.monitoring_snapshot.return_value = (SHA, BASE, "main", 2)
    intake_github.monitoring_files.return_value += [{"filename": "app.tsx", "patch": PATCH}]
    accepted = send(webhook_context, pr_payload("main", edited=True), delivery="retarget").json()
    assert accepted["status"] == "accepted"
    b.branch_rules = ["main"]
    db.commit()
    assert send(webhook_context, pr_payload("main"), delivery="both-match").json()["reason"] == "duplicate"
    assert db.query(Review).count() == 1
    review_pull_request.delay.assert_called_once()

    a.policy_enabled = b.policy_enabled = False
    db.commit()
    assert send(webhook_context, pr_payload("main", "c" * 40), delivery="paused").json()["reason"] == "monitoring_disabled"
    assert db.query(Review).count() == 1

    a.policy_enabled = True
    db.commit()
    intake_github.monitoring_snapshot.return_value = ("c" * 40, BASE, "main", 1)
    intake_github.monitoring_files.side_effect = GitHubError(503, "synthetic outage")
    assert send(webhook_context, pr_payload("main", "c" * 40), delivery="outage").status_code == 503
    assert db.query(Review).count() == 1 and db.query(AIReviewAttempt).count() == 0


def test_t024_signed_intake_ignores_revoked_live_grant(pipeline, monkeypatch):
    from app.database import get_db
    from app.main import app
    from fastapi.testclient import TestClient
    from test_github_webhooks import SECRET

    sessions, _, _ = pipeline
    github = github_routes.get_github_service()
    original = github.transport.handler
    github.transport.handler = lambda req: (httpx.Response(200, json={"total_count": 0, "repositories": []})
        if req.url.path.endswith("/repositories") else original(req))
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", SECRET)

    def database():
        with sessions() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, database)
    with TestClient(app) as client:
        result = send((client,), pr_payload("main"))
    assert result.status_code == 202
    assert result.json()["reason"] == "no_authorized_matching_subscription"
    with sessions() as db:
        assert db.query(Review).count() == 1 and db.query(AIReviewAttempt).count() == 0


@pytest.mark.parametrize("current", ["develop", "main"])
def test_t041_t042_retry_uses_requester_policy(retry_context, current):
    client, db, _, failed, metadata, dispatch = retry_context
    metadata["base"]["ref"] = current
    db.scalar(select(MonitoredRepository)).branch_rules = ["main"]
    db.commit()
    result = post(client, failed.id)
    assert result.status_code == (202 if current == "main" else 409)
    assert dispatch.call_count == (1 if current == "main" else 0)
    assert db.query(AIReviewAttempt).count() == 0


@pytest.mark.parametrize("at_egress", [False, True])
def test_t036_t043_worker_applies_latest_policy_before_any_paid_reservation(pipeline, monkeypatch, at_egress):
    sessions, identity, state = pipeline
    def pause():
        with sessions.begin() as db:
            db.scalar(select(MonitoredRepository)).policy_enabled = False

    if at_egress:
        original = worker.request_review

        def provider(*args, **kwargs):
            pause()
            return original(*args, **kwargs)

        monkeypatch.setattr(worker, "request_review", provider)
    else:
        pause()
    with pytest.raises(RuntimeError, match="monitoring settings"):
        tasks.review_pull_request.run(str(identity))
    with sessions() as db:
        assert db.get(Review, identity).error_code == "monitoring_policy"
        assert db.get(AIReviewAttempt, identity) is None
    assert not state["ai_calls"]


@pytest.mark.parametrize(("mode", "ref", "reason", "admitted"), [
    ("dry_run", "main", "candidate", 0), ("dry_run", "develop", "target_branch_excluded", 0),
    ("admit", "main", "accepted", 1), ("admit", "develop", "target_branch_excluded", 0),
])
def test_t037_t039_reconcile_enforces_policy(pipeline, monkeypatch, caplog, mode, ref, reason, admitted):
    sessions, _, state = pipeline
    monkeypatch.setenv("REVIEW_RECONCILIATION_MODE", mode)
    github = github_routes.get_github_service()
    original = github.transport.handler
    pr = pr_payload(ref, "c" * 40)["pull_request"]
    live = deepcopy(pr)
    live["base"]["repo"] = {"id": 10}
    live["changed_files"] = 1
    file_requests = []

    def handler(req):
        if req.url.path.endswith("/pulls"):
            return httpx.Response(200, json=[pr])
        if req.url.path.endswith("/files"):
            file_requests.append(req)
            return httpx.Response(200, json=[{"filename": "source.py", "patch": PATCH}])
        if req.url.path.endswith("/pulls/7"):
            return httpx.Response(200, json=live)
        return original(req)

    github.transport.handler = handler
    with sessions.begin() as db:
        db.scalar(select(MonitoredRepository)).branch_rules = ["main"]
        db.scalar(select(MonitoredRepository)).language_rules = ["Python"]
    with sessions() as db, caplog.at_level("INFO"):
        reconcile(db, tasks.clock, service_factory=lambda: github)
        assert db.query(Review).filter_by(reconciliation_source=True).count() == admitted
        assert f"outcome={reason}" in caplog.text
    assert len(file_requests) == (1 if ref == "main" else 0)
    assert not state["ai_calls"]


def test_t035_live_file_metadata_is_bounded_and_bound_to_snapshot(settings):
    pulls = "/repos/octocat/project/pulls/1"
    pr = {"number": 1, "state": "open", "merged": False, "head": {"sha": SHA},
          "base": {"repo": {"id": 10}, "sha": BASE, "ref": "main"}, "changed_files": 1}
    moves = False

    def handler(req):
        if req.url.path == f"{pulls}/files":
            assert req.url.params["per_page"] == "40"
            if moves:
                pr["base"]["ref"] = "develop"  # Even if both commit IDs remain unchanged.
            return httpx.Response(200, json=[{"filename": "source.py", "patch": PATCH}])
        assert req.url.path == pulls
        return httpx.Response(200, json=pr)

    service = GitHubService(settings, httpx.MockTransport(handler))
    args = ("test-token", "octocat/project", 10, 1)
    snapshot = service.monitoring_snapshot(*args)
    assert changed_languages(service.monitoring_files(*args, snapshot)) == {"Python"}
    moves = True
    with pytest.raises(GitHubError) as failure:
        service.monitoring_files(*args, snapshot)
    assert failure.value.health == "snapshot_changed"
    with pytest.raises(GitHubError) as failure:
        service.monitoring_files(*args, (SHA, BASE, "main", 41))
    assert failure.value.health == "context_limit"


def test_t028_postgres_policy_conflict(postgres_sessions, settings, monkeypatch):
    def handler(req):
        payload = INSTALLATION if req.url.path == "/app/installations/789" else {
            "repositories": [REPOSITORY], "total_count": 1,
        }
        return httpx.Response(200, json=payload)

    github = GitHubService(settings, httpx.MockTransport(handler))
    monkeypatch.setattr(github_routes, "get_github_service", lambda: github)
    with postgres_sessions() as db:
        monitor(db)
        selection = db.scalar(select(MonitoredRepository))
        store_credentials(selection.github_connection, github, UserCredentials(access_token="test-token"))
        user_id, version = selection.user_id, selection.id
        db.commit()
    barrier = Barrier(2, timeout=5)

    def update(branch):
        with postgres_sessions() as db:
            user = db.get(User, user_id)
            barrier.wait()
            payload = MonitoringPolicy(enabled=True, branches=[branch], languages=None, version=version)
            try:
                return put_policy(10, payload, user, db, Response()).branches
            except HTTPException as exc:
                assert exc.status_code == 409
                return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(update, ("main", "develop")))
    winner, = (value for value in outcomes if value)
    with postgres_sessions() as db:
        assert db.scalar(select(MonitoredRepository)).branch_rules == winner


def test_t026_postgres_upgrade_and_downgrade_keep_legacy_selection():
    if os.getenv("REVIEWPILOT_SECURITY_POSTGRES") != "1":
        pytest.skip("Requires disposable local PostgreSQL")
    schema = "req009_" + uuid4().hex
    admin = create_engine(POSTGRES)
    with admin.begin() as db:
        db.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(POSTGRES, connect_args={"options": f"-csearch_path={schema}"})

    def migrate(*args):
        subprocess.run([sys.executable, "-m", "alembic", *args], check=True, capture_output=True,
                       cwd=Path(__file__).resolve().parents[1],
                       env={**os.environ, "DATABASE_URL": POSTGRES, "PGOPTIONS": f"-c search_path={schema}"})

    try:
        migrate("upgrade", "0013")
        with Session(engine) as db:
            user = User(email="legacy@example.test")
            repo = Repository(github_repository_id=10, owner_login="owner", name="project",
                              full_name="owner/project", github_url="https://github.com/owner/project")
            connection = GitHubConnection(user=user, github_user_id=1, github_login="owner", installation_id=789)
            db.add_all([repo, connection])
            db.flush()
            identity = uuid4()
            db.execute(text("INSERT INTO monitored_repositories (id,user_id,repository_id,github_connection_id) "
                            "VALUES (:id,:user,:repo,:connection)"),
                       {"id": identity, "user": user.id, "repo": repo.id, "connection": connection.id})
            pr_id = uuid4()
            db.execute(text("INSERT INTO pull_requests (id, repository_id, number, base_branch, head_branch, "
                            "head_sha, github_url) VALUES (:id, :repository, 7, 'main', 'work', :head, :url)"),
                       {"id": pr_id, "repository": repo.id, "head": SHA, "url": repo.github_url + "/pull/7"})
            version = ReviewVersion(pull_request_id=pr_id, head_sha=SHA, base_sha=BASE, is_current=True)
            db.add(version)
            db.flush()
            review = Review(pull_request_id=pr_id, version_id=version.id, status=ReviewStatus.COMPLETED, commit_sha=SHA)
            db.add(review)
            db.flush()
            review_id, version_id = review.id, version.id
            db.commit()
        migrate("upgrade", "0014")
        with Session(engine) as db:
            row = db.get(MonitoredRepository, identity)
            assert row.is_active and row.policy_enabled and row.github_connection_id is not None
            assert row.branch_rules is row.language_rules is row.policy_revision is None
            assert db.get(Review, review_id).version_id == version_id
            assert db.get(ReviewVersion, version_id).is_current
            row.branch_rules = []
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()
        migrate("downgrade", "0013")
        with engine.connect() as db:
            assert db.scalar(text("SELECT is_active FROM monitored_repositories WHERE id=:id"), {"id": identity})
    finally:
        engine.dispose()
        with admin.begin() as db:
            db.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


def test_t043_postgres_manual_retry_observes_concurrent_policy_pause(postgres_sessions, settings):
    def handler(req):
        return httpx.Response(200, json=INSTALLATION if req.url.path == "/app/installations/789" else {
            "repositories": [REPOSITORY], "total_count": 1,
        })

    github = GitHubService(settings, httpx.MockTransport(handler))
    with postgres_sessions() as db:
        repo = monitor(db)
        selection = db.scalar(select(MonitoredRepository))
        store_credentials(selection.github_connection, github, UserCredentials(access_token="test-token"))
        review = Review(pull_request=PullRequest(repository=repo, number=7, head_sha=SHA, base_branch="main",
                         head_branch="work", github_url=repo.github_url + "/pull/7"),
                        status=ReviewStatus.FAILED, commit_sha=SHA)
        db.add(review)
        db.commit()
        user_id, review_id = selection.user_id, review.id
        engine = db.bind

    retry_reached_lock = Event()

    def observe(conn, cursor, statement, params, context, many):
        if "FROM github_connections" in statement and "FOR UPDATE" in statement:
            retry_reached_lock.set()

    def retry():
        with postgres_sessions() as db:
            with pytest.raises(HTTPException) as error:
                stage_retry(db, user_id, review_id, lambda: github)
            assert error.value.status_code == 409 and "monitoring settings" in error.value.detail

    with postgres_sessions() as writer, ThreadPoolExecutor(max_workers=1) as executor:
        writer.scalar(select(GitHubConnection).with_for_update())
        writer.scalar(select(MonitoredRepository)).policy_enabled = False
        writer.flush()
        event.listen(engine, "before_cursor_execute", observe)
        try:
            result = executor.submit(retry)
            try:
                assert retry_reached_lock.wait(timeout=5)
            finally:
                writer.commit()
            result.result(timeout=5)
        finally:
            event.remove(engine, "before_cursor_execute", observe)
    with postgres_sessions() as db:
        assert db.query(Review).count() == 1 and db.query(AIReviewAttempt).count() == 0


def test_t058_paused_policy_keeps_authorized_history_and_blocks_retry(retry_context):
    client, db, _, failed, _, dispatch = retry_context
    before = client.get("/api/reviews", headers=HEADERS)
    assert before.status_code == 200 and len(before.json()["reviews"]) == 1
    db.scalar(select(MonitoredRepository)).policy_enabled = False
    db.commit()
    assert client.get("/api/reviews", headers=HEADERS).json() == before.json()
    assert post(client, failed.id).status_code == 409
    dispatch.assert_not_called()
