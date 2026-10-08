"""Real RSA-signed session JWTs with mocked Clerk JWKS and user lookup."""

from dataclasses import replace
import json
import time

from cryptography.hazmat.primitives.asymmetric import rsa
import httpx
import jwt
import pytest

from app import config
from app.auth.dependencies import configured_provider, get_auth_provider, get_current_user
from app.auth.providers import ClerkProvider, InvalidToken, ProviderUnavailable
from app.config import AuthSettings
from test_auth import auth_context

ISSUER = "https://tenant.clerk.accounts.dev"
SETTINGS = AuthSettings("clerk", ISSUER, "", 5, ("http://localhost:5173",))


@pytest.fixture(scope="module")
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def session_token(signing_key, **changes):
    now = int(time.time())
    claims = {"iss": ISSUER, "sub": "user_123", "sid": "sess_123", "v": 2,
              "iat": now, "nbf": now - 5, "exp": now + 60,
              "azp": "http://localhost:5173"}
    claims.update(changes)
    return jwt.encode({k: v for k, v in claims.items() if v is not None}, signing_key,
                      algorithm="RS256", headers={"kid": "test-key"})


def provider(signing_key, settings=SETTINGS, user_changes=None, status=200):
    calls = []
    key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(signing_key.public_key()))
    key.update(kid="test-key", use="sig", alg="RS256")

    def handler(request):
        calls.append(str(request.url))
        if str(request.url) == ISSUER + "/.well-known/jwks.json":
            assert "authorization" not in request.headers
            return httpx.Response(status, json={"keys": [key]})
        assert str(request.url) == "https://api.clerk.com/v1/users/user_123"
        assert request.headers["authorization"] == "Bearer test-server-key"
        user = {"id": "user_123", "primary_email_address_id": "email_1",
                "email_addresses": [{"id": "email_1", "email_address": "Member@Example.com",
                                     "verification": {"status": "verified"}}],
                "first_name": "Test", "last_name": "Member"}
        user.update(user_changes or {})
        return httpx.Response(200, json=user)

    return ClerkProvider(settings, httpx.MockTransport(handler)), calls


def test_default_v2_session_without_audience_or_email(signing_key, auth_context):
    clerk, calls = provider(signing_key, replace(SETTINGS, clerk_secret_key="test-server-key"))
    client, db, _, app = auth_context
    app.dependency_overrides[get_auth_provider] = lambda: clerk
    response = client.get("/protected", headers={"Authorization": "Bearer " + session_token(signing_key)})
    assert response.status_code == 200
    assert response.json()["email"] == "member@example.com"
    assert response.json()["display_name"] == "Test Member"
    assert not any("userinfo" in call for call in calls)


def test_signed_custom_email_and_optional_nbf_aud(signing_key):
    clerk, calls = provider(signing_key)
    token = session_token(signing_key, nbf=None, aud="optional-audience",
                          email="member@example.com", email_verified=True)
    assert clerk.verify_token(token).subject == "user_123"
    clerk.verify_token(token)
    assert len(calls) == 1  # Cached JWKS; no email lookup.


@pytest.mark.parametrize("changes", [
    {"iss": "https://wrong.clerk.accounts.dev"}, {"iss": ISSUER + "/"},
    {"exp": int(time.time()) - 60}, {"exp": None},
    {"nbf": int(time.time()) + 3600}, {"azp": "http://localhost:3000"},
    {"azp": "https://attacker.test"}, {"azp": None},
    {"sub": None}, {"sid": None}, {"sts": "pending"},
    {"email": "member@example.com", "email_verified": False},
])
def test_rejects_invalid_claims_without_user_lookup(signing_key, changes, caplog):
    clerk, calls = provider(signing_key)
    token = session_token(signing_key, **changes)
    with pytest.raises(InvalidToken):
        clerk.verify_token(token)
    assert len(calls) == 1
    assert token not in caplog.text


def test_signature_tampering_and_algorithm_rejected(signing_key):
    clerk, calls = provider(signing_key)
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(InvalidToken):
        clerk.verify_token(session_token(other))
    with pytest.raises(InvalidToken):
        clerk.verify_token(jwt.encode({"sub": "user_123"}, "attacker", algorithm="HS256"))
    assert len(calls) == 1


def test_unknown_key_refreshes_jwks_without_logging_kid(signing_key, caplog):
    clerk, calls = provider(signing_key)
    token = jwt.encode({"sub": "user_123"}, signing_key, algorithm="RS256",
                       headers={"kid": "sensitive-untrusted-value"})
    with pytest.raises(InvalidToken):
        clerk.verify_token(token)
    assert len(calls) == 2
    assert "sensitive-untrusted-value" not in caplog.text
    assert token not in caplog.text


def test_explicit_audience(signing_key):
    clerk, _ = provider(signing_key, replace(SETTINGS, audience="reviewpilot"))
    for aud in (None, "wrong"):
        with pytest.raises(InvalidToken):
            clerk.verify_token(session_token(signing_key, aud=aud))
    assert clerk.verify_token(session_token(signing_key, aud="reviewpilot",
                                           email="a@example.com", email_verified=True)).subject == "user_123"


@pytest.mark.parametrize("status", [302, 401, 429, 500])
def test_jwks_outage_is_503(signing_key, status, auth_context):
    clerk, _ = provider(signing_key, status=status)
    client, _, _, app = auth_context
    app.dependency_overrides[get_auth_provider] = lambda: clerk
    assert client.get("/protected", headers={"Authorization": "Bearer " + session_token(signing_key)}).status_code == 503


def test_missing_server_key_for_default_token(signing_key):
    clerk, _ = provider(signing_key)
    with pytest.raises(ProviderUnavailable):
        clerk.verify_token(session_token(signing_key))


@pytest.mark.parametrize("changes", [
    {"id": "user_other"}, {"primary_email_address_id": "wrong"},
    {"email_addresses": [{"id": "email_1", "email_address": "a@example.com",
                          "verification": {"status": "unverified"}}]},
])
def test_untrusted_user_profile_rejected(signing_key, changes):
    clerk, _ = provider(signing_key, replace(SETTINGS, clerk_secret_key="test-server-key"), changes)
    with pytest.raises(InvalidToken):
        clerk.verify_token(session_token(signing_key))


@pytest.mark.parametrize("header", ["Bearer valid", "bearer valid", "  Bearer   valid  ", "Bearer\tvalid"])
def test_header_extracts_clean_token(auth_context, header):
    client, _, stub, _ = auth_context
    assert client.get("/protected", headers={"Authorization": header}).status_code == 200
    assert stub.calls == 1


@pytest.mark.parametrize("header", ['Bearer "valid"', "Bearer 'valid'", "Basic valid", "Bearer valid extra"])
def test_header_rejects_quotes_and_extra_tokens(auth_context, header):
    client, _, stub, _ = auth_context
    assert client.get("/protected", headers={"Authorization": header}).status_code == 401
    assert stub.calls == 0


@pytest.fixture
def clerk_environment(monkeypatch):
    monkeypatch.setattr(config, "load_dotenv", lambda *a, **kw: None)
    for key in ("AUTH_USERINFO_URL", "AUTH_AUDIENCE", "CLERK_SECRET_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("AUTH_PROVIDER", "clerk")
    monkeypatch.setenv("AUTH_ISSUER", ISSUER)
    monkeypatch.setenv("AUTH_TIMEOUT_SECONDS", "5")
    monkeypatch.setenv("AUTH_AUTHORIZED_PARTIES", "http://localhost:5173")


def test_clerk_environment_no_userinfo_or_audience(clerk_environment):
    assert config.get_auth_settings() == SETTINGS
    assert "test-server-key" not in repr(replace(SETTINGS, clerk_secret_key="test-server-key"))


@pytest.mark.parametrize("userinfo_url", [None, "http://obsolete.invalid/userinfo"])
def test_configured_clerk_authenticates_without_userinfo(
    signing_key, auth_context, clerk_environment, monkeypatch, userinfo_url,
):
    if userinfo_url is not None:
        monkeypatch.setenv("AUTH_USERINFO_URL", userinfo_url)
    monkeypatch.setenv("CLERK_SECRET_KEY", "test-server-key")
    settings = config.get_auth_settings()
    assert settings.userinfo_url == ""
    configured_provider.cache_clear()
    try:
        clerk = configured_provider(settings)
        assert isinstance(clerk, ClerkProvider)
        mock, calls = provider(signing_key, settings)
        clerk.transport = mock.transport
        client, _, _, app = auth_context
        app.dependency_overrides.pop(get_auth_provider)
        response = client.get("/protected", headers={
            "Authorization": "Bearer " + session_token(signing_key),
        })
        assert response.status_code == 200
        assert response.json()["email"] == "member@example.com"
        assert calls == [ISSUER + "/.well-known/jwks.json",
                         "https://api.clerk.com/v1/users/user_123"]
    finally:
        configured_provider.cache_clear()


def test_trailing_slash_configuration_returns_reported_503(
    auth_context, clerk_environment, monkeypatch,
):
    monkeypatch.setenv("AUTH_AUTHORIZED_PARTIES", "http://localhost:5173/")
    client, _, _, app = auth_context
    app.dependency_overrides.pop(get_auth_provider)
    response = client.get("/protected", headers={"Authorization": "Bearer test-token"})
    assert response.status_code == 503
    assert response.json() == {"detail": "Authentication provider is not configured"}


def test_factory_rejects_unknown_provider():
    with pytest.raises(ValueError, match="AUTH_PROVIDER"):
        configured_provider(replace(SETTINGS, provider="unknown"))


@pytest.mark.parametrize("party", ["http://attacker.test", "https://site.test/path", "https://u:p@site.test", "https://site.test/"])
def test_invalid_authorized_party_configuration(monkeypatch, party):
    monkeypatch.setattr(config, "load_dotenv", lambda *a, **kw: None)
    monkeypatch.setenv("AUTH_PROVIDER", "clerk")
    monkeypatch.setenv("AUTH_ISSUER", ISSUER)
    monkeypatch.setenv("AUTH_AUTHORIZED_PARTIES", party)
    with pytest.raises(ValueError, match="AUTH_AUTHORIZED_PARTIES"):
        config.get_auth_settings()


def test_legacy_userinfo_mismatch_produces_exact_reported_401(signing_key, auth_context):
    from app.auth.providers import OIDCProvider
    token = session_token(signing_key)
    calls = []

    def userinfo(request):
        calls.append(str(request.url))
        assert request.headers['authorization'] == 'Bearer ' + token
        return httpx.Response(401)

    legacy_settings = AuthSettings('oidc', ISSUER, ISSUER + '/oauth/userinfo', 5)
    legacy = OIDCProvider(legacy_settings, httpx.MockTransport(userinfo))
    client, _, _, app = auth_context
    app.dependency_overrides[get_auth_provider] = lambda: legacy
    response = client.get('/protected', headers={'Authorization': 'Bearer ' + token})
    assert response.status_code == 401
    assert response.json() == {'detail': 'Invalid or missing authentication credentials'}
    assert calls == [ISSUER + '/oauth/userinfo']


def test_key_rotation_refreshes_cached_jwks(signing_key):
    new_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    calls = []

    def handler(request):
        calls.append(str(request.url))
        key = signing_key if len(calls) == 1 else new_key
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
        jwk.update(kid='test-key' if len(calls) == 1 else 'rotated-key', alg='RS256', use='sig')
        return httpx.Response(200, json={'keys': [jwk]})

    clerk = ClerkProvider(SETTINGS, httpx.MockTransport(handler))
    first = session_token(signing_key, email='a@example.com', email_verified=True)
    clerk.verify_token(first)
    claims = jwt.decode(first, signing_key.public_key(), algorithms=['RS256'], issuer=ISSUER)
    rotated = jwt.encode(claims, new_key, algorithm='RS256', headers={'kid': 'rotated-key'})
    assert clerk.verify_token(rotated).subject == 'user_123'
    assert len(calls) == 2


@pytest.mark.parametrize('failure', ['timeout', 'json', 'empty_keys', 'redirect'])
def test_jwks_unavailable(signing_key, failure):
    def handler(request):
        if failure == 'timeout':
            raise httpx.ReadTimeout('timeout', request=request)
        if failure == 'json':
            return httpx.Response(200, content=b'not-json')
        if failure == 'redirect':
            return httpx.Response(302, headers={'Location': 'https://attacker.test'})
        return httpx.Response(200, json={'keys': []})

    clerk = ClerkProvider(SETTINGS, httpx.MockTransport(handler))
    with pytest.raises(ProviderUnavailable):
        clerk.verify_token(session_token(signing_key))
