"""Monitoring persistence using isolated SQLite and mocked GitHub HTTP."""

import httpx
import pytest
from sqlalchemy import select

from app.models import ConnectionStatus, GitHubConnection, MonitoredRepository, Repository, User, UserRole
from app.repositories.routes import router
from test_github import (
    HEADERS, INSTALLATION, REPOSITORY, connect, context as github_context, settings,
)

PATH = "/api/repositories/monitored"
SECOND = dict(REPOSITORY, id=20, name="second", full_name="octocat/second",
              html_url="https://github.com/octocat/second")


@pytest.fixture
def context(github_context):
    github_context[0].app.include_router(router)
    return github_context


def put(context, ids):
    return context[0].put(PATH, headers=HEADERS, json={"repository_ids": ids})


def test_get_empty_without_connection(context):
    client, _, _, requests, *_ = context
    response = client.get(PATH, headers=HEADERS)
    assert response.status_code == 200 and response.json() == {"repositories": []}
    assert requests == []


def test_successful_put_get_and_idempotency(context):
    assert connect(context)[0].status_code == 200
    client, db, _, requests, *_ = context
    response = put(context, [10])
    assert response.status_code == 200
    assert response.json() == {"repositories": [{
        "id": 10, "name": "project", "full_name": "octocat/project", "owner_login": "octocat",
        "private": True, "html_url": "https://github.com/octocat/project", "default_branch": "main",
        "language": "Python", "archived": False,
    }]}
    selection = db.scalar(select(MonitoredRepository))
    repo = db.scalar(select(Repository))
    assert selection.user_id == db.scalar(select(User)).id
    assert selection.github_connection_id == db.scalar(select(GitHubConnection)).id
    assert selection.repository_id == repo.id and selection.is_active
    original_ids = (selection.id, repo.id)
    assert put(context, [10]).json() == response.json()
    assert [(s.id, s.repository_id) for s in db.scalars(select(MonitoredRepository))] == [original_ids]
    before = len(requests)
    assert client.get(PATH, headers=HEADERS).json() == response.json()
    assert len(requests) == before + 2
    assert all(field not in response.text for field in ["user_id", "created_at", "connection_id", "token"])


def test_replace_set_and_refresh_metadata(context):
    connect(context)
    client, db, responses, *_ = context
    responses[("GET", "/user/installations/789/repositories")] = (200, {
        "repositories": [REPOSITORY, SECOND], "total_count": 2})
    assert put(context, [20, 10]).status_code == 200
    retained = db.scalar(select(MonitoredRepository).join(Repository).where(Repository.github_repository_id == 20))
    retained_id = retained.id
    renamed = dict(SECOND, name="renamed", full_name="octocat/renamed", default_branch="develop")
    responses[("GET", "/user/installations/789/repositories")] = (200, {"repositories": [renamed], "total_count": 1})
    response = put(context, [20])
    assert response.status_code == 200
    assert [r["id"] for r in response.json()["repositories"]] == [20]
    assert response.json()["repositories"][0]["full_name"] == "octocat/renamed"
    assert response.json()["repositories"][0]["default_branch"] == "develop"
    assert [s.id for s in db.scalars(select(MonitoredRepository))] == [retained_id]
    assert len(list(db.scalars(select(Repository)))) == 2
    assert client.get(PATH, headers=HEADERS).json() == response.json()


def test_duplicate_ids_are_deduplicated(context):
    connect(context)
    assert put(context, [10, 10, 10]).status_code == 200
    assert len(list(context[1].scalars(select(MonitoredRepository)))) == 1
    assert len(list(context[1].scalars(select(Repository)))) == 1


@pytest.mark.parametrize("ids", [[-1], [True], ["10"], [9223372036854775808]])
def test_invalid_selection(context, ids):
    assert put(context, ids).status_code == 422
    assert context[3] == []
    assert list(context[1].scalars(select(MonitoredRepository))) == []


def test_inaccessible_selection_is_atomic_even_for_existing_repository(context):
    connect(context)
    client, db, responses, *_ = context
    assert put(context, [10]).status_code == 200
    # A database record is never proof of current installation access.
    responses[("GET", "/user/installations/789/repositories")] = (200, {"repositories": [SECOND], "total_count": 1})
    assert put(context, [10, 20]).status_code == 403
    assert client.get(PATH, headers=HEADERS).json() == {"repositories": []}
    assert len(list(db.scalars(select(Repository)))) == 1


@pytest.mark.parametrize("state", ["missing", "disconnected", "missing-installation", "suspended"])
def test_no_active_connection(context, state):
    if state != "missing":
        connect(context)
        _, db, responses, *_ = context
        connection = db.scalar(select(GitHubConnection))
        if state == "disconnected":
            connection.status = ConnectionStatus.DISCONNECTED
        elif state == "missing-installation":
            connection.installation_id = None
        else:
            responses[("GET", "/app/installations/789")] = (200, dict(INSTALLATION, suspended_at="today"))
        db.commit()
    assert put(context, [10]).status_code == (403 if state == "suspended" else 409)
    assert list(context[1].scalars(select(MonitoredRepository))) == []


@pytest.mark.parametrize("method", ["get", "put"])
@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer invalid"}])
def test_unauthenticated(context, method, headers):
    kwargs = {"json": {"repository_ids": [10]}} if method == "put" else {}
    assert getattr(context[0], method)(PATH, headers=headers, **kwargs).status_code == 401
    assert context[3] == []
    assert list(context[1].scalars(select(MonitoredRepository))) == []


@pytest.mark.parametrize("path", ["/app/installations/789", "/user/installations/789/repositories"])
@pytest.mark.parametrize("status", [403, 404, 401, 500])
def test_github_failure_preserves_selection(context, path, status):
    connect(context)
    client, db, responses, *_ = context
    assert put(context, [10]).status_code == 200
    before = client.get(PATH, headers=HEADERS).json()
    responses[("GET", path)] = (status, {"message": "sensitive-token"})
    response = put(context, [20])
    expected = (503 if status == 500 else
                (503 if path.startswith("/app/") else 403) if status == 401 else status)
    assert response.status_code == expected and "sensitive-token" not in response.text
    read = client.get(PATH, headers=HEADERS)
    if expected == 503:
        assert read.status_code == 503
    else:
        assert read.json() == {"repositories": []}
    del responses[("GET", path)]
    assert client.get(PATH, headers=HEADERS).json() == before
    assert len(list(db.scalars(select(Repository)))) == 1


def test_authorization_checks_later_pages(context):
    connect(context)
    _, _, responses, requests, *_ = context

    def pages(request):
        page = int(request.url.params["page"])
        repos = [dict(REPOSITORY, id=index + 100) for index in range(100)] if page == 1 else [SECOND]
        return httpx.Response(200, json={"repositories": repos, "total_count": 101})

    responses[("GET", "/user/installations/789/repositories")] = pages
    assert put(context, [20]).status_code == 200
    assert [r.url.params["page"] for r in requests if r.url.path == "/user/installations/789/repositories"] == ["1", "2"]


def test_later_page_failure_is_atomic(context):
    connect(context)
    client, db, responses, *_ = context
    assert put(context, [10]).status_code == 200
    before = client.get(PATH, headers=HEADERS).json()

    def pages(request):
        if request.url.params["page"] == "1":
            return httpx.Response(200, json={"repositories": [SECOND], "total_count": 101})
        return httpx.Response(500, json={"message": "sensitive-token"})

    responses[("GET", "/user/installations/789/repositories")] = pages
    assert put(context, [20, 30]).status_code == 503
    assert client.get(PATH, headers=HEADERS).status_code == 503
    del responses[("GET", "/user/installations/789/repositories")]
    assert client.get(PATH, headers=HEADERS).json() == before
    assert len(list(db.scalars(select(Repository)))) == 1


def test_user_isolation_and_shared_repository_reuse(context):
    connect(context)
    client, db, _, _, provider, *_ = context
    assert put(context, [10]).status_code == 200
    first_selection = db.scalar(select(MonitoredRepository))
    provider.subject = "other-user"
    assert client.get(PATH, headers=HEADERS).json() == {"repositories": []}
    other = db.scalar(select(User).where(User.auth_subject == "other-user"))
    other.role = UserRole.ADMIN
    db.commit()
    assert put(context, [10]).status_code == 409
    assert connect(context)[0].status_code == 200
    assert put(context, [10]).status_code == 200
    assert len(list(db.scalars(select(Repository)))) == 1
    assert len(list(db.scalars(select(MonitoredRepository)))) == 2
    other_selection = db.scalar(select(MonitoredRepository).where(MonitoredRepository.user_id == other.id))
    other_selection.is_active = False
    db.commit()
    assert client.get(PATH, headers=HEADERS).json() == {"repositories": []}
    assert put(context, [10]).status_code == 200
    assert other_selection.is_active
    assert db.get(MonitoredRepository, first_selection.id) is not None


def test_application_registers_endpoints():
    from app.main import app

    schema = app.openapi()["paths"][PATH]
    assert "get" in schema and "put" in schema


def test_deselect_all_and_select_again(context):
    connect(context)
    client, db, _, requests, *_ = context
    assert put(context, [10]).status_code == 200
    before = len(requests)
    response = put(context, [])
    assert response.status_code == 200
    assert response.json() == {"repositories": []}
    assert client.get(PATH, headers=HEADERS).json() == {"repositories": []}
    assert list(db.scalars(select(MonitoredRepository))) == []
    assert len(list(db.scalars(select(Repository)))) == 1
    assert not any(request.url.path == "/user/installations/789/repositories" for request in requests[before:])
    assert put(context, []).status_code == 200
    assert put(context, [10]).status_code == 200
    assert len(list(db.scalars(select(MonitoredRepository)))) == 1
