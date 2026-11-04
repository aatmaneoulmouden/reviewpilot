"""GitHub integration with isolated SQLite and mocked HTTP only."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import parse_qs, urlsplit

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import jwt
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import config
from app.auth.dependencies import get_auth_provider
from app.auth.providers import AuthIdentity, InvalidToken
from app.config import GitHubSettings
from app.database import Base, get_db
from app.github import routes
from app.github.service import GitHubError, GitHubService
from app.models import ConnectionStatus, GitHubAuthorizationState, GitHubConnection, User, UserRole

HEADERS = {"Authorization": "Bearer valid"}
INSTALLATION = {"id": 789, "app_id": 123, "account": {"id": 456, "login": "octocat", "type": "User"}, "suspended_at": None}
REPOSITORY = {"id": 10, "name": "project", "full_name": "octocat/project", "owner": {"login": "octocat"},
              "private": True, "html_url": "https://github.com/octocat/project", "default_branch": "main",
              "description": None, "language": "Python", "archived": False, "disabled": False,
              "temp_clone_token": "sensitive-clone-token"}


@pytest.fixture(scope="module")
def settings():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    return GitHubSettings(123, pem, "client-id", "client-secret", "http://localhost:3000/github/callback",
                          user_token_key=Fernet.generate_key().decode())


class Provider:
    subject = "local-1"

    def verify_token(self, token):
        if token != "valid":
            raise InvalidToken()
        return AuthIdentity("https://auth.example", self.subject, self.subject + "@example.com")


@pytest.fixture
def context(monkeypatch, settings):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    requests = []
    responses = {}

    def handler(request):
        requests.append(request)
        route = (request.method, request.url.path)
        if route in responses:
            value = responses[route]
            if callable(value):
                return value(request)
            return httpx.Response(value[0], json=value[1])
        if route == ("GET", "/app"):
            return httpx.Response(200, json={"slug": "reviewpilot-dev"})
        if route == ("POST", "/login/oauth/access_token"):
            assert b'"client_secret":"client-secret"' in request.content
            return httpx.Response(200, json={"access_token": "user-token"})
        if route == ("GET", "/user"):
            assert request.headers["authorization"] == "Bearer user-token"
            return httpx.Response(200, json={"id": 456, "login": "octocat"})
        if route == ("GET", "/user/installations"):
            return httpx.Response(200, json={"installations": [INSTALLATION], "total_count": 1})
        if route == ("GET", "/app/installations/789"):
            return httpx.Response(200, json=INSTALLATION)
        if route == ("POST", "/app/installations/789/access_tokens"):
            return httpx.Response(201, json={"token": "installation-token", "expires_at": "2099-01-01T00:00:00Z"})
        if route == ("GET", "/user/installations/789/repositories"):
            assert request.headers["authorization"] == "Bearer user-token"
            return httpx.Response(200, json={"repositories": [REPOSITORY], "total_count": 1})
        raise AssertionError(f"Unexpected mocked route: {route}")

    service = GitHubService(settings, httpx.MockTransport(handler))
    monkeypatch.setattr(routes, "get_github_service", lambda: service)
    provider = Provider()
    app = FastAPI()
    app.include_router(routes.router)
    with Session(engine, expire_on_commit=False) as db:
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_auth_provider] = lambda: provider
        with TestClient(app) as client:
            yield client, db, responses, requests, provider, service
    engine.dispose()


def connect(context):
    client = context[0]
    start = client.post("/api/github/authorization", headers=HEADERS)
    assert start.status_code == 200
    state = parse_qs(urlsplit(start.json()["authorization_url"]).query)["state"][0]
    payload = {"installation_id": 789, "code": "authorization-code", "state": state, "setup_action": "install"}
    return client.post("/api/github/callback", headers=HEADERS, json=payload), payload


@pytest.mark.parametrize("method,path", [("get", "/connection"), ("get", "/repositories"),
    ("delete", "/connection"), ("post", "/authorization"), ("post", "/callback")])
def test_unauthenticated(context, method, path):
    client, db, _, requests, *_ = context
    kwargs = {"json": {"installation_id": 789, "code": "code", "state": "state"}} if path == "/callback" else {}
    assert getattr(client, method)("/api/github" + path, **kwargs).status_code == 401
    assert requests == [] and list(db.scalars(select(GitHubConnection))) == []


def test_no_connection(context):
    client, _, _, requests, *_ = context
    assert client.get("/api/github/connection", headers=HEADERS).json() == {
        "connected": False, "health": "not_connected", "connection": None}
    assert client.get("/api/github/repositories", headers=HEADERS).status_code == 409
    assert client.delete("/api/github/connection", headers=HEADERS).status_code == 200
    assert requests == []


def test_callback_persists_verified_identity_and_safe_lookup(context):
    response, _ = connect(context)
    assert response.status_code == 200 and response.json()["health"] == "healthy"
    client, db, _, _, _, _ = context
    connection = db.scalar(select(GitHubConnection))
    assert connection.user_id == db.scalar(select(User)).id
    assert connection.github_user_id == 456 and connection.github_login == "octocat"
    assert connection.installation_account_type == "User" and connection.installation_id == 789
    connection.credential_reference = "sensitive-secret-reference"
    db.commit()
    lookup = client.get("/api/github/connection", headers=HEADERS)
    assert lookup.status_code == 200 and lookup.json()["connected"] is True
    assert "credential" not in lookup.text and "secret" not in lookup.text and "token" not in lookup.text
    assert db.get(GitHubAuthorizationState, connection.user_id) is None


def test_successful_repositories_are_normalized_and_paginated(context):
    assert connect(context)[0].status_code == 200
    client, _, responses, requests, *_ = context
    responses[("GET", "/user/installations/789/repositories")] = (200, {"repositories": [REPOSITORY], "total_count": 3})
    response = client.get("/api/github/repositories?page=2&per_page=1", headers=HEADERS)
    assert response.status_code == 200
    data = response.json()
    assert data["total_count"] == 3 and data["page"] == 2 and data["has_more"] is True
    assert data["repositories"][0]["owner_login"] == "octocat"
    assert "temp_clone_token" not in response.text and "sensitive-clone-token" not in response.text
    assert requests[-1].url.params["page"] == "2" and requests[-1].url.params["per_page"] == "1"
    assert not any(request.url.path.endswith("access_tokens") for request in requests)


@pytest.mark.parametrize("status,expected", [(401, 403), (403, 403), (404, 404), (422, 400), (429, 503), (500, 503)])
def test_repository_api_failures_do_not_expose_upstream_body(context, status, expected):
    assert connect(context)[0].status_code == 200
    client, db, responses, _, *_ = context
    responses[("GET", "/user/installations/789/repositories")] = (status, {"message": "installation-token client-secret"})
    response = client.get("/api/github/repositories", headers=HEADERS)
    assert response.status_code == expected
    assert "installation-token" not in response.text and "client-secret" not in response.text


def test_expired_user_token_rotates_and_is_persisted(context):
    client, db, responses, requests, _, service = context

    def exchange(request):
        if b'"grant_type":"refresh_token"' in request.content:
            assert b'"refresh_token":"initial-refresh"' in request.content
            return httpx.Response(200, json={"access_token": "rotated", "refresh_token": "next-refresh", "expires_in": 3600})
        return httpx.Response(200, json={"access_token": "user-token", "refresh_token": "initial-refresh", "expires_in": 3600})

    responses[("POST", "/login/oauth/access_token")] = exchange
    assert connect(context)[0].status_code == 200
    connection = db.scalar(select(GitHubConnection))
    connection.credential_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()

    def repositories(request):
        assert request.headers["authorization"] == "Bearer rotated"
        return httpx.Response(200, json={"repositories": [], "total_count": 0})

    responses[("GET", "/user/installations/789/repositories")] = repositories
    for _ in range(2):
        assert client.get("/api/github/repositories", headers=HEADERS).status_code == 200
    assert len([r for r in requests if r.url.path == "/login/oauth/access_token"]) == 2
    assert "next-refresh" not in connection.encrypted_user_credentials
    assert service.decrypt_credentials(connection.encrypted_user_credentials).refresh_token == "next-refresh"


@pytest.mark.parametrize("failure,health", [(404, "disconnected"), (403, "forbidden"), (500, "unavailable"), (401, "invalid_credentials")])
def test_lookup_reports_live_health(context, failure, health):
    assert connect(context)[0].status_code == 200
    client, _, responses, *_ = context
    responses[("GET", "/app/installations/789")] = (failure, {"message": "secret"})
    response = client.get("/api/github/connection", headers=HEADERS)
    assert response.status_code == 200 and response.json()["health"] == health
    assert response.json()["connected"] is (failure != 404)


def test_suspension_blocks_repositories_and_recovers(context):
    assert connect(context)[0].status_code == 200
    client, _, responses, *_ = context
    responses[("GET", "/app/installations/789")] = (200, dict(INSTALLATION, suspended_at="2026-01-01T00:00:00Z"))
    assert client.get("/api/github/connection", headers=HEADERS).json()["health"] == "suspended"
    assert client.get("/api/github/repositories", headers=HEADERS).status_code == 403
    responses.pop(("GET", "/app/installations/789"))
    assert client.get("/api/github/repositories", headers=HEADERS).status_code == 200


def test_disconnect_is_owner_scoped_even_for_admin(context):
    assert connect(context)[0].status_code == 200
    client, db, _, requests, provider, _ = context
    original = db.scalar(select(GitHubConnection))
    provider.subject = "other-user"
    assert client.get("/api/github/connection", headers=HEADERS).json()["connection"] is None
    other_user = db.scalar(select(User).where(User.auth_subject == "other-user"))
    other_user.role = UserRole.ADMIN
    db.commit()
    assert client.get("/api/github/repositories", headers=HEADERS).status_code == 409
    request_count = len(requests)
    assert client.delete("/api/github/connection", headers=HEADERS).json()["connected"] is False
    db.refresh(original)
    assert original.status == ConnectionStatus.CONNECTED and len(requests) == request_count


def test_disconnect_and_reconnect_reuse_existing_record(context):
    assert connect(context)[0].status_code == 200
    client, db, *_ = context
    original = db.scalar(select(GitHubConnection))
    original.credential_reference = "opaque-reference"
    db.commit()
    response = client.delete("/api/github/connection", headers=HEADERS)
    assert response.status_code == 200 and response.json()["health"] == "disconnected"
    assert original.disconnected_at is not None and original.credential_reference is None
    assert client.get("/api/github/repositories", headers=HEADERS).status_code == 409
    assert client.delete("/api/github/connection", headers=HEADERS).status_code == 200
    assert connect(context)[0].json()["connection"]["id"] == str(original.id)
    assert len(list(db.scalars(select(GitHubConnection)))) == 1 and original.disconnected_at is None


def test_state_is_user_bound_expiring_and_single_use(context):
    response, payload = connect(context)
    assert response.status_code == 200
    client, db, _, requests, provider, _ = context
    before = len(requests)
    assert client.post("/api/github/callback", headers=HEADERS, json=payload).status_code == 400
    assert len(requests) == before
    start = client.post("/api/github/authorization", headers=HEADERS).json()
    payload["state"] = parse_qs(urlsplit(start["authorization_url"]).query)["state"][0]
    pending = db.scalar(select(GitHubAuthorizationState))
    assert pending.state_hash == hashlib.sha256(payload["state"].encode()).hexdigest()
    provider.subject = "other-user"
    assert client.post("/api/github/callback", headers=HEADERS, json=payload).status_code == 400
    provider.subject = "local-1"
    pending.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    assert client.post("/api/github/callback", headers=HEADERS, json=payload).status_code == 400


@pytest.mark.parametrize("kind", ["inaccessible", "wrong-owner", "wrong-app", "suspended", "bad-code"])
def test_callback_rejects_untrusted_installations(context, kind):
    client, db, responses, *_ = context
    if kind == "inaccessible":
        responses[("GET", "/user/installations")] = (200, {"installations": []})
    elif kind == "wrong-owner":
        responses[("GET", "/user")] = (200, {"id": 999, "login": "attacker"})
    elif kind == "wrong-app":
        responses[("GET", "/app/installations/789")] = (200, dict(INSTALLATION, app_id=999))
    elif kind == "suspended":
        responses[("GET", "/app/installations/789")] = (200, dict(INSTALLATION, suspended_at="today"))
    else:
        responses[("POST", "/login/oauth/access_token")] = (200, {"error": "bad_verification_code"})
    assert connect(context)[0].status_code in {400, 403, 409}
    assert list(db.scalars(select(GitHubConnection))) == []


@pytest.mark.parametrize("role,expected", [("admin", 200), ("member", 403)])
def test_organization_requires_active_admin(context, role, expected):
    _, _, responses, *_ = context
    responses[("GET", "/app/installations/789")] = (200, dict(INSTALLATION, account={"id": 999, "login": "organization", "type": "Organization"}))
    responses[("GET", "/user/memberships/orgs/organization")] = (200, {"role": role, "state": "active"})
    assert connect(context)[0].status_code == expected


def test_callback_validation_never_echoes_credentials(context):
    response = context[0].post("/api/github/callback", headers=HEADERS,
                               json={"installation_id": -1, "code": "super-secret-code", "state": "secret-state"})
    assert response.status_code == 422 and "secret" not in response.text


def test_app_jwt_is_signed_and_short_lived(settings):
    service = GitHubService(settings)
    public_key = serialization.load_pem_private_key(settings.private_key.encode(), password=None).public_key()
    claims = jwt.decode(service.app_jwt(), public_key, algorithms=["RS256"])
    assert claims["iss"] == "123" and claims["exp"] - claims["iat"] == 600
    assert "PRIVATE KEY" not in repr(settings) and "client-secret" not in repr(settings)


def test_invalid_key_is_sanitized(settings):
    with pytest.raises(GitHubError, match="not configured") as caught:
        GitHubService(replace(settings, private_key="secret-invalid-key"))
    assert "secret-invalid-key" not in str(caught.value)


def test_timeout_and_invalid_json_are_sanitized(settings):
    def timeout(request):
        raise httpx.ReadTimeout("secret-token", request=request)
    with pytest.raises(GitHubError, match="unavailable"):
        GitHubService(settings, httpx.MockTransport(timeout)).get_installation(789)
    for response in [httpx.Response(200, content=b"secret-token"), httpx.Response(200, json={})]:
        with pytest.raises(GitHubError, match="Invalid response"):
            GitHubService(settings, httpx.MockTransport(lambda request: response)).get_installation(789)


def test_github_settings_support_key_paths_and_escaped_pem(monkeypatch, tmp_path, settings):
    monkeypatch.setattr(config, "load_dotenv", lambda *a, **kw: None)
    monkeypatch.setenv("GITHUB_APP_ID", "123")
    monkeypatch.delenv("GITHUB_PRIVATE_KEY", raising=False)
    path = tmp_path / "test.pem"
    path.write_text(settings.private_key)
    monkeypatch.setenv("GITHUB_PRIVATE_KEY_PATH", str(path))
    assert config.get_github_settings().private_key == settings.private_key
    monkeypatch.setenv("GITHUB_PRIVATE_KEY", settings.private_key.replace("\n", "\\n"))
    assert config.get_github_settings().private_key == settings.private_key
    monkeypatch.setenv("GITHUB_TIMEOUT_SECONDS", "nan")
    with pytest.raises(ValueError, match="credentials"):
        config.get_github_settings()


def test_authorization_state_migration_sql():
    backend = Path(__file__).resolve().parents[1]
    env = dict(os.environ, DATABASE_URL="postgresql://localhost/test")
    for direction, revisions, expected in [("upgrade", "0003:0004", "CREATE TABLE github_authorization_states"),
                                           ("downgrade", "0004:0003", "DROP TABLE github_authorization_states")]:
        result = subprocess.run([sys.executable, "-m", "alembic", direction, revisions, "--sql"],
                                cwd=backend, env=env, capture_output=True, text=True, check=True)
        assert expected in result.stdout


def test_authorization_restart_invalidates_previous_state(context):
    client, db, _, requests, *_ = context
    first = client.post("/api/github/authorization", headers=HEADERS).json()
    state = parse_qs(urlsplit(first["authorization_url"]).query)["state"][0]
    second = client.post("/api/github/authorization", headers=HEADERS).json()
    assert second["installation_url"].startswith("https://github.com/apps/reviewpilot-dev/installations/new?")
    assert len(list(db.scalars(select(GitHubAuthorizationState)))) == 1
    before = len(requests)
    assert client.post("/api/github/callback", headers=HEADERS, json={
        "installation_id": 789, "code": "code", "state": state}).status_code == 400
    assert len(requests) == before
    client.delete("/api/github/connection", headers=HEADERS)
    assert list(db.scalars(select(GitHubAuthorizationState))) == []


def test_user_installations_are_paginated(context):
    _, _, responses, *_ = context
    def pages(request):
        installations = [{"id": index} for index in range(100)] if request.url.params["page"] == "1" else [INSTALLATION]
        return httpx.Response(200, json={"installations": installations})
    responses[("GET", "/user/installations")] = pages
    assert connect(context)[0].status_code == 200


def test_malformed_repository_response(context):
    assert connect(context)[0].status_code == 200
    client, _, responses, *_ = context
    responses[("GET", "/user/installations/789/repositories")] = (200, {"repositories": [{}], "total_count": 1})
    response = client.get("/api/github/repositories", headers=HEADERS)
    assert response.status_code == 503 and response.json()["detail"] == "GitHub repository authorization is unavailable"


def test_rate_limiting_and_redirects_do_not_leak_or_forward_credentials(settings):
    for status, headers in [(403, {"x-ratelimit-remaining": "0"}),
                            (302, {"Location": "https://untrusted.example"})]:
        calls = []
        def handler(request):
            calls.append(request)
            return httpx.Response(status, headers=headers, json={"message": "secret-token"})
        with pytest.raises(GitHubError) as caught:
            GitHubService(settings, httpx.MockTransport(handler)).get_installation(789)
        assert caught.value.status_code == 503 and len(calls) == 1


def test_missing_oauth_configuration_is_sanitized(settings):
    service = GitHubService(replace(settings, client_secret=""))
    with pytest.raises(GitHubError, match="not configured"):
        service.verify_callback("secret-code", 789)
