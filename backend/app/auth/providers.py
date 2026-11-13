"""Provider boundary: adapters must verify tokens before returning an identity."""

from dataclasses import dataclass
from typing import Protocol
import logging
from urllib.parse import quote

import jwt

import httpx

from app.config import AuthSettings


class InvalidToken(Exception):
    """The provider rejected a token or could not verify its identity claims."""


class ExpiredToken(InvalidToken):
    """Optional adapter distinction; both invalid and expired tokens produce 401."""


class ProviderUnavailable(Exception):
    """Verification could not complete because the provider is unavailable."""


@dataclass(frozen=True)
class AuthIdentity:
    provider: str
    subject: str
    email: str
    display_name: str | None = None


class AuthProvider(Protocol):
    def verify_token(self, token: str) -> AuthIdentity:
        """Return a trusted identity with a verified email, or raise an auth error."""
        ...


class OIDCProvider:
    """Delegate access-token validity/expiry to a configured HTTPS UserInfo endpoint.

    The issuer is the persistent identity namespace. Endpoint and issuer must be
    configured from the same trusted provider tenant. No unverified JWT is decoded.
    """

    def __init__(self, settings: AuthSettings, transport: httpx.BaseTransport | None = None):
        self.settings = settings
        self.transport = transport

    def verify_token(self, token: str) -> AuthIdentity:
        try:
            with httpx.Client(timeout=self.settings.timeout_seconds,
                              follow_redirects=False, transport=self.transport) as client:
                response = client.get(self.settings.userinfo_url, headers={
                    "Authorization": f"Bearer {token}", "Accept": "application/json",
                })
        except httpx.RequestError:
            raise ProviderUnavailable() from None
        if response.status_code in (400, 401, 403):
            raise InvalidToken()
        if response.status_code != 200:
            raise ProviderUnavailable()
        try:
            claims = response.json()
        except ValueError:
            raise InvalidToken() from None
        return identity_from_claims(self.settings.issuer, claims)


def identity_from_claims(issuer: str, claims: dict) -> AuthIdentity:
    if not isinstance(claims, dict) or claims.get("email_verified") is not True:
        raise InvalidToken()
    subject, email, name = claims.get("sub"), claims.get("email"), claims.get("name")
    if not isinstance(subject, str) or not subject.strip() or len(subject) > 255:
        raise InvalidToken()
    if (not isinstance(email, str) or not email.strip() or len(email.strip()) > 320
            or email.count("@") != 1 or any(c.isspace() for c in email.strip())
            or not all(email.strip().split("@"))):
        raise InvalidToken()
    if name is not None and (not isinstance(name, str) or len(name) > 255):
        raise InvalidToken()
    return AuthIdentity(issuer, subject, email.strip().lower(), name)


logger = logging.getLogger(__name__)


class ClerkJWKSClient(jwt.PyJWKClient):
    """PyJWT key selection/rotation with bounded HTTP and no redirects."""

    def __init__(self, provider):
        super().__init__(provider.settings.issuer.rstrip("/") + "/.well-known/jwks.json")
        self.provider = provider

    def fetch_data(self):
        data = self.provider.get_json(self.uri)
        if (not isinstance(data, dict) or not isinstance(data.get("keys"), list)
                or not data["keys"]):
            raise ProviderUnavailable()
        if self.jwk_set_cache is not None:
            self.jwk_set_cache.put(data)
        return data


class ClerkProvider:
    """Validate session JWTs before resolving a verified email for local users."""

    def __init__(self, settings: AuthSettings, transport: httpx.BaseTransport | None = None):
        self.settings = settings
        self.transport = transport
        self.jwks = ClerkJWKSClient(self)

    def get_json(self, url: str, headers: dict | None = None, *, missing_user=False):
        try:
            with httpx.Client(timeout=self.settings.timeout_seconds, follow_redirects=False,
                              transport=self.transport) as client:
                response = client.get(url, headers=headers)
        except httpx.RequestError:
            raise ProviderUnavailable() from None
        # Errors from server credentials/JWKS are availability/configuration errors,
        # not evidence that the user's session token is invalid.
        if missing_user and response.status_code == 404:
            raise InvalidToken()
        if response.status_code != 200:
            raise ProviderUnavailable()
        try:
            return response.json()
        except ValueError:
            raise ProviderUnavailable() from None

    def verify_token(self, token: str) -> AuthIdentity:
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str) or not header["kid"]:
                raise InvalidToken()
            key = self.jwks.get_signing_key(header["kid"])
            claims = jwt.decode(
                token, key.key, algorithms=["RS256"], issuer=self.settings.issuer,
                audience=self.settings.audience,
                options={"require": ["iss", "sub", "exp", "sid"],
                         "verify_signature": True, "verify_iss": True,
                         "verify_exp": True, "verify_nbf": True,
                         "verify_aud": self.settings.audience is not None},
            )
        except (jwt.InvalidTokenError, jwt.PyJWKClientError) as error:
            # Never log exception text: e.g. an attacker-controlled kid can contain secrets.
            logger.warning("Clerk JWT validation failed: %s", type(error).__name__)
            if isinstance(error, jwt.ExpiredSignatureError):
                raise ExpiredToken() from None
            raise InvalidToken() from None
        except (jwt.PyJWKError, jwt.exceptions.PyJWKSetError, ValueError, TypeError):
            raise ProviderUnavailable() from None
        subject = claims.get("sub")
        if (not isinstance(subject, str) or not subject or len(subject) > 255
                or not isinstance(claims.get("sid"), str) or not claims["sid"]):
            raise InvalidToken()
        if self.settings.authorized_parties and claims.get("azp") not in self.settings.authorized_parties:
            logger.warning("Clerk JWT validation failed: unauthorized party")
            raise InvalidToken()
        if claims.get("sts") == "pending":
            logger.warning("Clerk JWT validation failed: pending session")
            raise InvalidToken()
        # Custom signed claims may supply a verified email. Default v2 session
        # claims do not; retrieve the primary verified email through Clerk BAPI.
        if "email" in claims or "email_verified" in claims:
            return identity_from_claims(self.settings.issuer, claims)
        return self.verified_primary_identity(subject)

    def verified_primary_identity(self, subject: str) -> AuthIdentity:
        if not self.settings.clerk_secret_key:
            logger.warning("Clerk identity validation failed: CLERK_SECRET_KEY missing for user lookup")
            raise ProviderUnavailable()
        user = self.get_json("https://api.clerk.com/v1/users/" + quote(subject, safe=""),
                             {"Authorization": "Bearer " + self.settings.clerk_secret_key}, missing_user=True)
        if not isinstance(user, dict) or user.get("id") != subject:
            raise InvalidToken()
        emails = user.get("email_addresses")
        if not isinstance(emails, list):
            raise InvalidToken()
        primary = next((e for e in emails if isinstance(e, dict)
                        and e.get("id") == user.get("primary_email_address_id")), None)
        if (not primary or not isinstance(primary.get("verification"), dict)
                or primary["verification"].get("status") != "verified"):
            raise InvalidToken()
        name = " ".join(part for part in (user.get("first_name"), user.get("last_name"))
                        if isinstance(part, str) and part) or None
        return identity_from_claims(self.settings.issuer, {
            "sub": subject, "email": primary.get("email_address"),
            "email_verified": True, "name": name,
        })
