"""Provider boundary: adapters must verify tokens before returning an identity."""

from dataclasses import dataclass
from typing import Protocol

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
        return AuthIdentity(self.settings.issuer, subject, email.strip().lower(), name)
