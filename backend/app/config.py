"""Environment configuration shared by the API and migration runner."""

import os
import math
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError


@dataclass(frozen=True)
class AuthSettings:
    provider: str
    issuer: str
    userinfo_url: str
    timeout_seconds: float


def get_auth_settings() -> AuthSettings:
    """Load provider configuration lazily so public routes need no auth setup."""
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
    provider = os.getenv("AUTH_PROVIDER", "").strip()
    if provider != "oidc":
        raise ValueError("AUTH_PROVIDER must be oidc")
    values = {}
    for key in ("AUTH_ISSUER", "AUTH_USERINFO_URL"):
        value = os.getenv(key, "").strip()
        url = urlsplit(value)
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or url.password is not None or url.fragment or len(value) > 512):
            raise ValueError(f"{key} must be an HTTPS URL without credentials or fragments")
        values[key] = value
    try:
        timeout = float(os.getenv("AUTH_TIMEOUT_SECONDS", "5"))
    except ValueError:
        raise ValueError("AUTH_TIMEOUT_SECONDS must be a positive finite number") from None
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("AUTH_TIMEOUT_SECONDS must be a positive finite number")
    return AuthSettings(provider, values["AUTH_ISSUER"], values["AUTH_USERINFO_URL"], timeout)


def get_database_url() -> URL:
    """Read backend/.env without overriding variables supplied by the process."""
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
    value = os.getenv("DATABASE_URL", "").strip()
    if not value:
        raise ValueError("DATABASE_URL must be set in the environment or backend/.env")

    try:
        url = make_url(value)
    except ArgumentError:
        raise ValueError("DATABASE_URL must be a valid PostgreSQL connection URL") from None

    # Plain PostgreSQL URLs should use the installed Psycopg 3 driver.
    if url.drivername in {"postgres", "postgresql", "postgresql+psycopg"}:
        return url.set(drivername="postgresql+psycopg")
    raise ValueError("DATABASE_URL must use postgresql:// or postgresql+psycopg://")
