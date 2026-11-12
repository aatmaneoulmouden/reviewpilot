"""SEC-F001 regressions with signed webhooks and mocked GitHub/AI HTTP."""

from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from app.models import ConnectionStatus, GitHubConnection, MonitoredRepository, PullRequest, Repository, Review, ReviewStatus
from app.reviews import service, tasks
from app.reviews.results import ERRORS
from app.webhooks.routes import router as webhook_router
from test_github import HEADERS, INSTALLATION, REPOSITORY, connect
from test_github_webhooks import SECRET, send
from test_monitored_repositories import PATH, SECOND, put
from test_review_inbox import github_context, monitored_context, seed
from test_review_processing import pipeline as worker_pipeline, settings
from test_review_tasks import context as task_context

REPOSITORIES = ("GET", "/user/installations/789/repositories")
REVIEWS = "/api/reviews"


def assert_no_data(client):
    assert client.get(PATH, headers=HEADERS).json() == {"repositories": []}
    assert client.get(REVIEWS, headers=HEADERS).json() == {"reviews": []}


@pytest.fixture
def context(task_context):
    # The worker pipeline's context dependency seeds a committed queued review.
    return task_context


@pytest.fixture
def inbox(monitored_context, monkeypatch):
    from app.reviews.routes import router as review_router

    client = monitored_context[0]
    client.app.include_router(review_router)
    client.app.include_router(webhook_router)
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", SECRET)
    seed(monitored_context)
    return monitored_context


def test_t001_current_access_and_no_cache(inbox):
    client = inbox[0]
    for path, key in [(PATH, "repositories"), (REVIEWS, "reviews"), ("/api/github/repositories", "repositories")]:
        response = client.get(path, headers=HEADERS)
        assert response.status_code == 200 and response.json()[key]
        assert response.headers["cache-control"] == "no-store"


def test_t002_disconnect_restricts_but_retains_history(inbox):
    client, db, *_ = inbox
    assert client.delete("/api/github/connection", headers=HEADERS).status_code == 200
    assert client.get("/api/github/repositories", headers=HEADERS).status_code == 409
    assert_no_data(client)
    assert db.scalar(select(GitHubConnection)).encrypted_user_credentials is None
    assert db.query(Review).count() == len(ReviewStatus)
    assert db.scalar(select(MonitoredRepository)).is_active is False


def test_t003_t010_signed_installation_deletion_is_scoped_and_idempotent(inbox):
    client, db, *_ = inbox
    event = {"action": "deleted", "installation": {"id": 789}}
    unrelated = {"action": "deleted", "installation": {"id": 987}}
    assert send(inbox, unrelated, "installation", "unrelated").status_code == 202
    assert len(client.get(REVIEWS, headers=HEADERS).json()["reviews"]) == len(ReviewStatus)
    assert send(inbox, event, "installation", headers={"X-Hub-Signature-256": "bad"}).status_code == 401
    assert send(inbox, event, "installation").json() == {"status": "accepted"}
    assert_no_data(client)
    connection = db.scalar(select(GitHubConnection))
    timestamp = connection.disconnected_at
    assert connection.status == ConnectionStatus.DISCONNECTED and timestamp is not None
    assert send(inbox, event, "installation").json()["reason"] == "duplicate"
    assert db.scalar(select(GitHubConnection)).disconnected_at == timestamp
    assert connect(inbox)[0].status_code == 404  # GitHub mock still advertises the old installation.
    assert_no_data(client)


def test_t004_repository_removal_preserves_other_selection(inbox):
    client, _, responses, *_ = inbox
    responses[REPOSITORIES] = (200, {"repositories": [REPOSITORY, SECOND], "total_count": 2})
    assert put(inbox, [10, 20]).status_code == 200
    event = {"action": "removed", "installation": {"id": 789}, "repositories_removed": [{"id": 10}]}
    assert send(inbox, event, "installation_repositories").status_code == 202
    assert [repo["id"] for repo in client.get(PATH, headers=HEADERS).json()["repositories"]] == [20]
    assert client.get(REVIEWS, headers=HEADERS).json() == {"reviews": []}
    discovery = client.get("/api/github/repositories?per_page=1", headers=HEADERS).json()
    assert [repo["id"] for repo in discovery["repositories"]] == [20]
    assert discovery["total_count"] == 1 and discovery["has_more"] is False
    assert put(inbox, [10]).status_code == 403
    added = {"action": "added", "installation": {"id": 789}, "repositories_added": [{"id": 10}]}
    assert send(inbox, added, "installation_repositories", "added").status_code == 202
    assert client.get(REVIEWS, headers=HEADERS).json() == {"reviews": []}


def test_suspend_and_unsuspend_require_live_user_access(inbox):
    client, _, responses, *_ = inbox
    installation = {"id": 789}
    assert send(inbox, {"action": "suspend", "installation": installation}, "installation").status_code == 202
    assert_no_data(client)
    responses[REPOSITORIES] = (200, {"repositories": [], "total_count": 0})
    assert send(inbox, {"action": "unsuspend", "installation": installation}, "installation", "resume").status_code == 202
    assert_no_data(client)


def test_t005_user_permission_loss_with_active_installation(inbox):
    client, db, responses, *_ = inbox
    responses[REPOSITORIES] = (200, {"repositories": [], "total_count": 0})
    assert_no_data(client)
    assert db.scalar(select(GitHubConnection)).status == ConnectionStatus.CONNECTED


def test_t006_review_id_cannot_bypass_user_scope(inbox):
    client, db, _, _, provider, *_ = inbox
    identity = db.scalar(select(Review.id))
    provider.subject = "unrelated"
    assert client.get(f"{REVIEWS}/{identity}", headers=HEADERS).status_code == 404
    assert client.get(f"{REVIEWS}?id={identity}", headers=HEADERS).json() == {"reviews": []}


def test_t007_shared_repository_peer_keeps_access(inbox):
    client, _, responses, _, provider, _ = inbox
    provider.subject = "peer"
    responses[("POST", "/login/oauth/access_token")] = (200, {"access_token": "peer-token"})
    responses[("GET", "/user")] = (200, {"id": 457, "login": "peer"})
    responses[("GET", "/app/installations/789")] = (200, dict(
        INSTALLATION, account={"id": 900, "login": "team", "type": "Organization"},
    ))
    responses[("GET", "/user/memberships/orgs/team")] = (200, {"role": "admin", "state": "active"})

    def repositories(request):
        assert request.headers["authorization"] in {"Bearer user-token", "Bearer peer-token"}
        return httpx.Response(200, json={"repositories": [REPOSITORY], "total_count": 1})

    responses[REPOSITORIES] = repositories
    assert connect(inbox)[0].status_code == 200
    assert put(inbox, [10]).status_code == 200
    provider.subject = "local-1"
    assert len(client.get(REVIEWS, headers=HEADERS).json()["reviews"]) == len(ReviewStatus)
    client.delete("/api/github/connection", headers=HEADERS).raise_for_status()
    assert_no_data(client)
    provider.subject = "peer"
    assert len(client.get(REVIEWS, headers=HEADERS).json()["reviews"]) == len(ReviewStatus)


def test_t008_revoked_queued_review_does_not_fetch_context_or_call_ai(worker_pipeline):
    sessions, identity, state = worker_pipeline
    with sessions() as db:
        db.scalar(select(GitHubConnection)).status = ConnectionStatus.DISCONNECTED
        db.commit()
    with pytest.raises(RuntimeError, match=ERRORS["authorization"]):
        tasks.review_pull_request.run(str(identity))
    assert state["github_calls"] == [] and state["ai_calls"] == []


def test_t009_provider_failure_exposes_no_data(inbox):
    client, _, responses, *_ = inbox
    responses[REPOSITORIES] = (503, {"message": "protected content"})
    for path in (PATH, REVIEWS, "/api/github/repositories"):
        response = client.get(path, headers=HEADERS)
        assert response.status_code == 503 and "protected content" not in response.text


def test_t011_filter_before_limit(inbox):
    client, db, responses, *_ = inbox
    responses[REPOSITORIES] = (200, {"repositories": [REPOSITORY, SECOND], "total_count": 2})
    assert put(inbox, [10, 20]).status_code == 200
    repo = db.scalar(select(Repository).where(Repository.github_repository_id == 20))
    latest = max(db.scalars(select(Review.created_at)))
    pr = PullRequest(repository=repo, number=2, title="revoked private PR",
                     base_branch="main", head_branch="feature", head_sha="b" * 40,
                     github_url=f"{repo.github_url}/pull/2")
    db.add(Review(pull_request=pr, commit_sha="b" * 40, created_at=latest + timedelta(seconds=1)))
    db.commit()
    assert client.get(f"{REVIEWS}?limit=1", headers=HEADERS).json()["reviews"][0]["title"] == pr.title
    responses[REPOSITORIES] = (200, {"repositories": [REPOSITORY], "total_count": 1})
    result = client.get(f"{REVIEWS}?limit=1", headers=HEADERS).json()
    assert [row["title"] for row in result["reviews"]] == ["Improve checks"]


@pytest.mark.parametrize("boundary", ["before_ai", "before_persistence"])
def test_t012_revocation_during_worker_processing(worker_pipeline, monkeypatch, boundary):
    sessions, identity, state = worker_pipeline

    def revoke_after(operation):
        def wrapped(*args, **kwargs):
            result = operation(*args, **kwargs)
            with sessions() as db:
                db.scalar(select(GitHubConnection)).status = ConnectionStatus.DISCONNECTED
                db.commit()
            return result
        return wrapped

    method = "build_context" if boundary == "before_ai" else "request_review"
    monkeypatch.setattr(service, method, revoke_after(getattr(service, method)))
    with pytest.raises(RuntimeError, match=ERRORS["authorization"]):
        tasks.review_pull_request.run(str(identity))
    with sessions() as db:
        review = db.get(Review, identity)
        assert review.error_code == "authorization" and review.summary is None and not review.findings
        assert db.scalar(select(GitHubConnection)).status == ConnectionStatus.DISCONNECTED
    assert len(state["ai_calls"]) == (boundary == "before_persistence")
