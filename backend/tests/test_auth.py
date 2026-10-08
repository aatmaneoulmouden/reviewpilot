"""Auth integration uses a test-only route, isolated DB, and mocked provider HTTP."""

from dataclasses import replace
import os
from pathlib import Path
import subprocess
import sys

import httpx
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import config
from app.auth.dependencies import get_auth_provider, get_current_user
from app.auth.providers import (
    AuthIdentity, ExpiredToken, InvalidToken, OIDCProvider, ProviderUnavailable,
)
from app.config import AuthSettings
from app.database import Base, get_db
from app.models import User, UserRole

SETTINGS = AuthSettings("oidc", "https://auth.example.test/", "https://auth.example.test/userinfo", 5)
IDENTITY = AuthIdentity(SETTINGS.issuer, "subject-1", "member@example.com", "Member")


class StubProvider:
    identity = IDENTITY
    calls = 0

    def verify_token(self, token):
        self.calls += 1
        if token == "expired":
            raise ExpiredToken()
        if token != "valid":
            raise InvalidToken()
        return self.identity


@pytest.fixture
def auth_context():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        app = FastAPI()
        provider = StubProvider()

        @app.get("/protected")
        def protected(user: User = Depends(get_current_user)):
            return {"id": str(user.id), "email": user.email, "display_name": user.display_name}

        app.dependency_overrides[get_db] = lambda: session
        app.dependency_overrides[get_auth_provider] = lambda: provider
        with TestClient(app) as client:
            yield client, session, provider, app
    engine.dispose()


@pytest.mark.parametrize("header", [None, "", "Basic token", "Bearer", "Bearer bad token", "Bearer invalid", "Bearer expired"])
def test_unauthorized(auth_context, header):
    client, session, provider, _ = auth_context
    response = client.get("/protected", headers={} if header is None else {"Authorization": header})
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert list(session.scalars(select(User))) == []
    if header not in ("Bearer invalid", "Bearer expired"):
        assert provider.calls == 0


def test_missing_header_is_401_without_configuration(auth_context, monkeypatch):
    client, _, _, app = auth_context
    app.dependency_overrides.pop(get_auth_provider)
    monkeypatch.setattr(config, "load_dotenv", lambda *a, **kw: None)
    monkeypatch.delenv("AUTH_PROVIDER", raising=False)
    assert client.get("/protected").status_code == 401
    assert client.get("/protected", headers={"Authorization": "Bearer valid"}).status_code == 503


def test_valid_token_creates_user_and_reuses_it(auth_context):
    client, session, provider, _ = auth_context
    first = client.get("/protected", headers={"Authorization": "Bearer valid"})
    second = client.get("/protected", headers={"Authorization": "bearer valid"})
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    user = session.scalar(select(User))
    assert user.auth_provider == IDENTITY.provider and user.auth_subject == IDENTITY.subject
    assert user.email == IDENTITY.email and user.display_name == IDENTITY.display_name
    assert user.role == UserRole.MEMBER
    assert len(list(session.scalars(select(User)))) == 1


def test_sync_existing_email_and_changed_identity_fields(auth_context):
    client, session, provider, _ = auth_context
    user = User(email="Member@Example.com", role=UserRole.ADMIN)
    session.add(user)
    session.commit()
    original_id = str(user.id)
    response = client.get("/protected", headers={"Authorization": "Bearer valid"})
    assert response.status_code == 200 and response.json()["id"] == original_id
    provider.identity = replace(IDENTITY, email="new@example.com", display_name="New Name")
    response = client.get("/protected", headers={"Authorization": "Bearer valid"})
    assert response.status_code == 200 and response.json()["id"] == original_id
    assert user.email == "new@example.com" and user.display_name == "New Name"
    assert user.role == UserRole.ADMIN
    provider.identity = replace(provider.identity, display_name=None)
    assert client.get("/protected", headers={"Authorization": "Bearer valid"}).status_code == 200
    assert user.display_name == "New Name"


@pytest.mark.parametrize("different_provider", [False, True])
def test_cannot_take_over_bound_email(auth_context, different_provider):
    client, session, provider, _ = auth_context
    client.get("/protected", headers={"Authorization": "Bearer valid"})
    provider.identity = replace(IDENTITY, subject="attacker", provider="other" if different_provider else IDENTITY.provider)
    assert client.get("/protected", headers={"Authorization": "Bearer valid"}).status_code == 401
    assert session.scalar(select(User)).auth_subject == IDENTITY.subject


def test_email_change_collision_preserves_users(auth_context):
    client, session, provider, _ = auth_context
    client.get("/protected", headers={"Authorization": "Bearer valid"})
    session.add(User(email="taken@example.com"))
    session.commit()
    provider.identity = replace(IDENTITY, email="taken@example.com")
    assert client.get("/protected", headers={"Authorization": "Bearer valid"}).status_code == 401
    assert session.scalar(select(User).where(User.auth_subject == IDENTITY.subject)).email == IDENTITY.email


def test_provider_outage_does_not_create_user(auth_context):
    client, session, provider, _ = auth_context
    def unavailable(token):
        raise ProviderUnavailable()
    provider.verify_token = unavailable
    assert client.get("/protected", headers={"Authorization": "Bearer valid"}).status_code == 503
    assert list(session.scalars(select(User))) == []


def oidc_response(status=200, claims=None, content=None):
    def handler(request):
        assert str(request.url) == SETTINGS.userinfo_url
        assert request.headers["authorization"] == "Bearer secret-token"
        if content is not None:
            return httpx.Response(status, content=content)
        return httpx.Response(status, json=claims)
    return OIDCProvider(SETTINGS, httpx.MockTransport(handler))


def test_oidc_verifies_remote_identity():
    identity = oidc_response(claims={"sub": "subject-1", "email": "Member@Example.com", "email_verified": True, "name": "Member"}).verify_token("secret-token")
    assert identity == IDENTITY


@pytest.mark.parametrize("status", [400, 401, 403])
def test_oidc_rejects_invalid_or_expired_access_tokens(status):
    with pytest.raises(InvalidToken):
        oidc_response(status).verify_token("secret-token")


@pytest.mark.parametrize("claims", [None, [], {},
    {"sub": "s", "email": "a@example.com", "email_verified": False},
    {"sub": "s", "email": "a@example.com", "email_verified": "true"},
    {"sub": "", "email": "a@example.com", "email_verified": True},
    {"sub": "s", "email": "bad", "email_verified": True},
    {"sub": "s", "email": "@example.com", "email_verified": True},
    {"sub": "s", "email": "a@example.com", "email_verified": True, "name": 42},
])
def test_oidc_rejects_incomplete_untrusted_claims(claims):
    with pytest.raises(InvalidToken):
        oidc_response(claims=claims).verify_token("secret-token")


def test_oidc_rejects_non_json_response():
    with pytest.raises(InvalidToken):
        oidc_response(content=b"not json").verify_token("secret-token")


@pytest.mark.parametrize("status", [302, 429, 500])
def test_oidc_does_not_follow_redirects_and_reports_outages(status):
    with pytest.raises(ProviderUnavailable):
        oidc_response(status).verify_token("secret-token")


def test_oidc_timeout():
    def handler(request):
        raise httpx.ReadTimeout("timeout", request=request)
    with pytest.raises(ProviderUnavailable):
        OIDCProvider(SETTINGS, httpx.MockTransport(handler)).verify_token("secret-token")


@pytest.fixture
def auth_environment(monkeypatch):
    monkeypatch.setattr(config, "load_dotenv", lambda *a, **kw: None)
    for key in ("AUTH_AUTHORIZED_PARTIES", "AUTH_AUDIENCE", "CLERK_SECRET_KEY"):
        monkeypatch.delenv(key, raising=False)
    for key, value in {"AUTH_PROVIDER": "oidc", "AUTH_ISSUER": SETTINGS.issuer,
                       "AUTH_USERINFO_URL": SETTINGS.userinfo_url, "AUTH_TIMEOUT_SECONDS": "5"}.items():
        monkeypatch.setenv(key, value)


def test_auth_settings(auth_environment):
    assert config.get_auth_settings() == SETTINGS


@pytest.mark.parametrize("key,value", [
    ("AUTH_PROVIDER", "unknown"), ("AUTH_ISSUER", ""),
    ("AUTH_USERINFO_URL", "http://auth.example.test"),
    ("AUTH_USERINFO_URL", "https://user:password@auth.example.test"),
    ("AUTH_TIMEOUT_SECONDS", "0"), ("AUTH_TIMEOUT_SECONDS", "nan"),
    ("AUTH_TIMEOUT_SECONDS", "abc"),
])
def test_auth_settings_reject_invalid_configuration(auth_environment, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    with pytest.raises(ValueError, match=key):
        config.get_auth_settings()


def test_identity_constraints(auth_context):
    _, session, _, _ = auth_context
    session.add(User(email="first@example.com", auth_provider=IDENTITY.provider, auth_subject=IDENTITY.subject))
    session.commit()
    with pytest.raises(IntegrityError), session.begin_nested():
        session.add(User(email="second@example.com", auth_provider=IDENTITY.provider, auth_subject=IDENTITY.subject))
        session.flush()
    with pytest.raises(IntegrityError), session.begin_nested():
        session.add(User(email="third@example.com", auth_provider=IDENTITY.provider))
        session.flush()


def test_concurrent_creation_retries_and_reuses_winner(auth_context, monkeypatch):
    client, session, _, _ = auth_context
    original_commit = session.commit
    calls = 0
    winner = User(email=IDENTITY.email, auth_provider=IDENTITY.provider,
                  auth_subject=IDENTITY.subject)

    def commit_with_race():
        nonlocal calls
        calls += 1
        if calls == 1:
            # Simulate another request committing the identity before our insert.
            session.rollback()
            session.add(winner)
            original_commit()
            raise IntegrityError("concurrent insert", {}, Exception("unique conflict"))
        original_commit()

    monkeypatch.setattr(session, "commit", commit_with_race)
    response = client.get("/protected", headers={"Authorization": "Bearer valid"})
    assert response.status_code == 200 and response.json()["id"] == str(winner.id)
    assert calls == 2 and len(list(session.scalars(select(User)))) == 1


def test_repeated_integrity_conflict_rolls_back(auth_context, monkeypatch):
    client, session, _, _ = auth_context
    calls = 0

    def failed_commit():
        nonlocal calls
        calls += 1
        session.flush()
        raise IntegrityError("insert", {}, Exception("unique conflict"))

    monkeypatch.setattr(session, "commit", failed_commit)
    assert client.get("/protected", headers={"Authorization": "Bearer valid"}).status_code == 401
    assert calls == 2 and list(session.scalars(select(User))) == []


def test_auth_migration_sql():
    backend = Path(__file__).resolve().parents[1]
    env = dict(os.environ, DATABASE_URL="postgresql://localhost/test")
    command = [sys.executable, "-m", "alembic"]
    upgrade = subprocess.run(command + ["upgrade", "0002:0003", "--sql"], cwd=backend, env=env, capture_output=True, text=True, check=True).stdout
    downgrade = subprocess.run(command + ["downgrade", "0003:0002", "--sql"], cwd=backend, env=env, capture_output=True, text=True, check=True).stdout
    assert "ADD COLUMN auth_provider" in upgrade and "ADD COLUMN auth_subject" in upgrade
    assert "uq_user_auth_identity" in upgrade and "ck_user_auth_identity_pair" in upgrade
    assert "DROP COLUMN auth_subject" in downgrade and "DROP COLUMN auth_provider" in downgrade
