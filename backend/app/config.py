"""Environment configuration shared by the API and migration runner."""

import os
import math
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError


@dataclass(frozen=True)
class GitHubSettings:
    app_id: int
    private_key: str = field(repr=False)
    client_id: str = ""
    client_secret: str = field(default="", repr=False)
    callback_url: str = ""
    timeout_seconds: float = 10
    user_token_key: str = field(default="", repr=False)


def get_github_settings() -> GitHubSettings:
    """Load keys only when GitHub is used; never include credentials in errors."""
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
    try:
        app_id = int(os.getenv("GITHUB_APP_ID", ""))
        timeout = float(os.getenv("GITHUB_TIMEOUT_SECONDS", "10"))
        if app_id <= 0 or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError()
        private_key = os.getenv("GITHUB_PRIVATE_KEY", "").replace("\\n", "\n")
        if not private_key:
            key_path = Path(os.getenv("GITHUB_PRIVATE_KEY_PATH", "")).expanduser()
            if not key_path.is_absolute():
                key_path = Path(__file__).resolve().parents[1] / key_path
            private_key = key_path.read_text()
        if not private_key.strip():
            raise ValueError()
    except (ValueError, OSError):
        raise ValueError("GitHub App credentials are not configured") from None
    callback_url = os.getenv("GITHUB_CALLBACK_URL", "").strip()
    if callback_url:
        url = urlsplit(callback_url)
        if (not url.hostname or url.username or url.password or url.fragment or url.query
                or (url.scheme != "https" and not (
                    url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1"}))):
            raise ValueError("GITHUB_CALLBACK_URL must be a trusted callback URL")
    return GitHubSettings(app_id, private_key, os.getenv("GITHUB_CLIENT_ID", "").strip(),
                          os.getenv("GITHUB_CLIENT_SECRET", "").strip(), callback_url, timeout,
                          os.getenv("GITHUB_USER_TOKEN_KEY", ""))


@dataclass(frozen=True)
class AuthSettings:
    provider: str
    issuer: str
    userinfo_url: str
    timeout_seconds: float
    authorized_parties: tuple[str, ...] = ()
    audience: str | None = None
    clerk_secret_key: str = field(default="", repr=False)


def get_auth_settings() -> AuthSettings:
    """Load provider configuration lazily so public routes need no auth setup."""
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
    provider = os.getenv("AUTH_PROVIDER", "").strip()
    if provider not in {"oidc", "clerk"}:
        raise ValueError("AUTH_PROVIDER must be oidc or clerk")
    values = {}
    for key in (("AUTH_ISSUER", "AUTH_USERINFO_URL") if provider == "oidc" else ("AUTH_ISSUER",)):
        value = os.getenv(key, "").strip()
        url = urlsplit(value)
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or url.password is not None or url.fragment or len(value) > 512):
            raise ValueError(f"{key} must be an HTTPS URL without credentials or fragments")
        values[key] = value
    parties = tuple(p.strip() for p in os.getenv("AUTH_AUTHORIZED_PARTIES", "").split(",") if p.strip())
    for party in parties:
        url = urlsplit(party)
        if (not url.hostname or url.username is not None or url.password is not None
                or url.path or url.query or url.fragment or not (
                    url.scheme == "https" or (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}))):
            raise ValueError("AUTH_AUTHORIZED_PARTIES must contain exact HTTPS or localhost HTTP origins "
                             "without paths or trailing slashes")
    try:
        timeout = float(os.getenv("AUTH_TIMEOUT_SECONDS", "5"))
    except ValueError:
        raise ValueError("AUTH_TIMEOUT_SECONDS must be a positive finite number") from None
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("AUTH_TIMEOUT_SECONDS must be a positive finite number")
    return AuthSettings(provider, values["AUTH_ISSUER"], values.get("AUTH_USERINFO_URL", ""), timeout,
                        parties, os.getenv("AUTH_AUDIENCE", "").strip() or None,
                        os.getenv("CLERK_SECRET_KEY", "").strip())


def get_github_webhook_secret() -> str:
    """Webhook verification needs only its secret, not App or Clerk credentials."""
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
    secret = os.getenv("GITHUB_WEBHOOK_SECRET", "")
    if not secret.strip():
        raise ValueError("GitHub webhook secret is not configured")
    return secret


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


def get_redis_url() -> str:
    """Use one Redis URL for Celery; never echo credentials in errors."""
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
    value = os.getenv("REDIS_URL", "").strip()
    try:
        url = urlsplit(value)
        if url.scheme not in {"redis", "rediss"} or not url.hostname:
            raise ValueError()
        url.port  # Validate the port without including the URL in errors.
    except ValueError:
        raise ValueError("REDIS_URL must be a valid redis:// or rediss:// URL") from None
    return value


@dataclass(frozen=True)
class ReviewAISettings:
    api_key: str = field(repr=False)
    model: str
    timeout_seconds: float = 60


def get_review_ai_settings() -> ReviewAISettings:
    """An explicit model is required; there is no mock or implicit fallback."""
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
    key = os.getenv("OPENAI_API_KEY", "").strip()
    model = os.getenv("OPENAI_REVIEW_MODEL", "").strip()
    try:
        timeout = float(os.getenv("OPENAI_REVIEW_TIMEOUT_SECONDS", "60"))
        if not key or not model or len(model) > 100 or not math.isfinite(timeout) or not 1 <= timeout <= 120:
            raise ValueError()
    except ValueError:
        raise ValueError("Review AI configuration is missing or invalid") from None
    return ReviewAISettings(key, model, timeout)


@dataclass(frozen=True)
class ReviewProtectionSettings:
    webhook_max_body_bytes: int
    quota_limit: int
    quota_window_seconds: int
    max_concurrent: int


def get_review_protection_settings() -> ReviewProtectionSettings:
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
    try:
        values = [int(os.getenv(name, default)) for name, default in (
            ("GITHUB_WEBHOOK_MAX_BODY_BYTES", "1048576"),
            ("AI_REVIEW_QUOTA_LIMIT", "100"),
            ("AI_REVIEW_QUOTA_WINDOW_SECONDS", "86400"),
            ("AI_REVIEW_MAX_CONCURRENT", "2"),
        )]
        if any(value < 1 or value > 2147483647 for value in values):
            raise ValueError()
        return ReviewProtectionSettings(*values)
    except ValueError:
        raise ValueError("Review protection configuration is invalid") from None


@dataclass(frozen=True)
class RepositoryContextSettings:
    enabled: bool = False
    max_candidates: int = 40
    max_files: int = 6
    max_file_bytes: int = 24_000
    max_total_bytes: int = 72_000
    max_excerpt_bytes: int = 2_000
    max_tokens: int = 6_000
    max_github_requests: int = 12
    timeout_seconds: int = 15
    allowed_extensions: tuple[str, ...] = (
        ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs", ".java", ".rb",
        ".md", ".rst", ".toml", ".mod", ".json", ".ini", ".cfg", ".yaml", ".yml", ".txt",
    )
    excluded_patterns: tuple[str, ...] = ()


def get_repository_context_settings() -> RepositoryContextSettings:
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
    enabled = os.getenv("AI_CONTEXT_ENABLED", "false").strip().lower()
    if enabled in {"false", "0"}:
        return RepositoryContextSettings()
    defaults = RepositoryContextSettings()
    try:
        if enabled not in {"true", "1"}:
            raise ValueError()
        limits = {}
        for field_name, ceiling in (
            ("max_candidates", 200), ("max_files", 20), ("max_file_bytes", 48_000),
            ("max_total_bytes", 144_000), ("max_excerpt_bytes", 8_000), ("max_tokens", 16_000),
            ("max_github_requests", 32), ("timeout_seconds", 30),
        ):
            value = int(os.getenv(f"AI_CONTEXT_{field_name.upper()}", str(getattr(defaults, field_name))))
            if not 1 <= value <= ceiling:
                raise ValueError()
            limits[field_name] = value
        extensions = os.getenv("AI_CONTEXT_ALLOWED_EXTENSIONS", ",".join(defaults.allowed_extensions))
        exclusions = os.getenv("AI_CONTEXT_EXCLUDED_PATTERNS", "")
        return RepositoryContextSettings(
            enabled=True, **limits,
            allowed_extensions=tuple(ext.strip().lower() for ext in extensions.split(",") if ext.strip()),
            excluded_patterns=tuple(pattern.strip() for pattern in exclusions.split(",") if pattern.strip()),
        )
    except ValueError:
        raise ValueError("Repository context configuration is invalid") from None


def review_validation_enabled() -> bool:
    """Only an explicit true requests validation; executor admission is separate."""
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
    return os.getenv("REVIEW_VALIDATION_ENABLED", "").strip().lower() == "true"
