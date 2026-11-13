"""Provider configuration, private templates and sanitized submission results."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import escape
from os import getenv
import re
from typing import Protocol
from urllib.parse import urlsplit
from uuid import UUID

import httpx


@dataclass(frozen=True)
class Settings:
    provider: str
    base_url: str
    sender: str
    api_key: str = field(repr=False)
    attempts: int = 5
    base_delay: int = 30
    max_delay: int = 1800
    jitter: int = 25
    max_age: int = 43200
    timeout: int = 8


def settings() -> Settings | None:
    mode = getenv("NOTIFICATION_EMAIL_PROVIDER", "off")
    if mode not in {"resend", "mock"}:
        return None
    sender = getenv("NOTIFICATION_EMAIL_FROM", "").strip()
    key = getenv("NOTIFICATION_RESEND_API_KEY", "").strip() if mode == "resend" else ""
    origin = getenv("NOTIFICATION_APP_URL", "").strip().rstrip("/")
    try:
        url = urlsplit(origin)
        if (not url.hostname or url.username is not None or url.password is not None or url.path
                or url.query or url.fragment or any(c.isspace() for c in origin)
                or any(c in origin for c in '\\<>"\'?#')
                or not (url.scheme == "https" or (
                    mode == "mock" and url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1"}))
                or not re.fullmatch(r"[^\s@<>\x00-\x1f]+@[^\s@<>\x00-\x1f]+", sender)
                or len(sender) > 320 or (mode == "resend" and not key)):
            return None
        url.port  # Reject malformed ports.

        def bounded(name, default, low, high):
            value = int(getenv("NOTIFICATION_" + name, str(default)))
            if not low <= value <= high:
                raise ValueError()
            return value

        return Settings(mode, origin, sender, key, bounded("MAX_ATTEMPTS", 5, 1, 10),
                        bounded("BASE_DELAY_SECONDS", 30, 1, 3600),
                        bounded("MAX_DELAY_SECONDS", 1800, 1, 3600),
                        bounded("JITTER_PERCENT", 25, 0, 100),
                        bounded("MAX_AGE_SECONDS", 43200, 60, 82800),
                        bounded("TIMEOUT_SECONDS", 8, 1, 15))
    except ValueError:
        return None


MESSAGES = {
    "completed": ("Completed", "Your pull request review is complete. Results are available in ReviewPilot."),
    "partial": ("Partially Completed", "Some review results are available. One or more processing stages could not complete."),
    "failed": ("Failed", "Your pull request review could not complete. A manual retry may be available in ReviewPilot."),
}


def message(config: Settings, recipient: str, review_id: UUID, event: str) -> dict:
    title, body = MESSAGES[event]
    link = f"{config.base_url}/reviews?review={review_id}"
    return {
        "from": config.sender,
        "to": [recipient],
        "subject": f"ReviewPilot: Pull Request Review {title}",
        "text": f"{body}\n\nOpen in ReviewPilot: {link}",
        "html": f'<p>{escape(body)}</p><p><a href="{escape(link, quote=True)}">Open in ReviewPilot</a></p>',
    }


@dataclass(frozen=True)
class Submission:
    state: str
    reason: str | None = None
    message_id: str | None = None
    retry_after: datetime | None = None


class EmailProvider(Protocol):
    idempotent: bool

    def send(self, payload: dict, key: str) -> Submission: ...


def retry_after(value: str) -> datetime | None:
    try:
        if value.isascii() and value.isdigit():
            return datetime.now(timezone.utc) + timedelta(seconds=min(int(value), 86400))
        date = parsedate_to_datetime(value)
        return date.astimezone(timezone.utc) if date.tzinfo else None
    except (ValueError, TypeError, OverflowError):
        return None


class Resend:
    idempotent = True

    def __init__(self, config: Settings, transport=None):
        self.config = config
        self.transport = transport

    def send(self, payload, key):
        try:
            with httpx.Client(timeout=self.config.timeout, follow_redirects=False, trust_env=False,
                              transport=self.transport) as client:
                response = client.post("https://api.resend.com/emails", json=payload, headers={
                    "Authorization": f"Bearer {self.config.api_key}", "Idempotency-Key": key,
                })
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            return Submission("retry", "provider_connection")
        except httpx.RequestError:
            return Submission("uncertain", "provider_transport")
        try:
            data = response.json()
        except ValueError:
            data = None
        body = data if isinstance(data, dict) else {}
        code = response.status_code
        after = retry_after(response.headers.get("retry-after", ""))
        if 200 <= code < 300:
            try:
                return Submission("accepted", message_id=str(UUID(body["id"])))
            except (KeyError, TypeError, ValueError, AttributeError):
                return Submission("uncertain", "invalid_acceptance")
        if code == 429:
            return Submission("retry", "provider_rate_limit", retry_after=after)
        if code in {408, 425} or code >= 500:
            return Submission("uncertain", "provider_unavailable", retry_after=after)
        if code == 409 and body.get("name") == "concurrent_idempotent_requests":
            return Submission("uncertain", "provider_in_progress")
        if code == 409:
            return Submission("ambiguous", "provider_key_conflict")
        return Submission("failed", "provider_rejected")


class MockProvider:
    idempotent = False

    def send(self, payload, key):
        return Submission("accepted", message_id=key)


def provider_for(config: Settings) -> EmailProvider:
    return Resend(config) if config.provider == "resend" else MockProvider()
