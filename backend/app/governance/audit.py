"""Write audit events with typed references and a closed event vocabulary."""

from enum import Enum
from uuid import UUID

from app.models import AuditEvent


class Event(Enum):
    CONNECT = ("authorization", "connection", "connected")
    DISCONNECT = ("authorization", "connection", "disconnected")
    INSTALLATION = ("authorization", "installation", "installation_changed")
    REPOSITORY_ACCESS = ("authorization", "repository", "repository_access_changed")
    GOVERNANCE_DENIED = ("authorization", "repository", "governance_access")
    MONITORING = ("configuration", "subscription", "monitoring_changed")
    BRANCHES = ("configuration", "subscription", "branch_policy_changed")
    LANGUAGES = ("configuration", "subscription", "language_policy_changed")
    EMAIL_PREFERENCES = ("configuration", "user", "email_preferences_changed")
    EMAIL_SUPPRESSED = ("notification", "attempt", "email_suppressed")
    EMAIL_ACCEPTED = ("notification", "attempt", "email_accepted")
    EMAIL_FAILED = ("notification", "attempt", "email_delivery_failed")
    EMAIL_RECOVERED = ("notification", "attempt", "email_recovered")
    TOOL_STARTED = ("validation", "attempt", "tool_started")
    TOOL_COMPLETED = ("validation", "attempt", "tool_completed")
    TOOL_FAILED = ("validation", "attempt", "tool_failed")
    DISPOSITION = ("disposition", "finding", "disposition_changed")
    POLICY = ("governance", "repository", "retention_policy_published")
    RETENTION_HOLD = ("governance", "pull_request", "retention_hold_changed")
    EXTERNAL_CLEANUP = ("governance", "pull_request", "external_cleanup_verified")
    DELETE_REQUESTED = ("governance", "pull_request", "deletion_requested")
    DELETED = ("governance", "pull_request", "review_history_deleted")
    DELETE_FAILED = ("governance", "pull_request", "deletion_failed")


SAFE_REASONS = {
    "added", "removed", "deleted", "created", "suspend", "unsuspend", "missing_grant",
    "acknowledge", "dismiss", "escalate", "resolve", "reopen",
    "completed", "failed", "timed_out", "unavailable", "incomplete", "execution_error",
    "provider_disabled", "acceptance_unknown", "retry_exhausted", "email_unverified",
    "review_unavailable", "subscription_or_preference", "identity_unavailable",
    "delivery_payload_changed", "authorization_unavailable", "provider_connection",
    "provider_transport", "invalid_acceptance", "provider_rate_limit", "provider_unavailable",
    "provider_in_progress", "provider_key_conflict", "provider_rejected",
    "draft", "approved", "active", "hold_set", "hold_released", "enabled", "disabled",
}
SAFE_TOOLS = {"ruff", "bandit"}


def record(db, event: Event, *, actor_id=None, actor_type=None, repository_id=None,
           github_repository_id=None, installation_id=None, target_id=None, outcome="succeeded",
           reason=None, correlation_id=None, related_event_id=None, policy_version=None, tool=None):
    event_type, target_type, action = event.value
    actor_type = actor_type or ("user" if actor_id else "system")
    references = (actor_id, repository_id, target_id, correlation_id, related_event_id)
    if any(value is not None and not isinstance(value, UUID) for value in references):
        raise ValueError("Invalid audit reference")
    if reason is not None and reason not in SAFE_REASONS:
        raise ValueError("Invalid audit reason")
    if tool is not None and tool not in SAFE_TOOLS:
        raise ValueError("Invalid audit tool")
    db.add(AuditEvent(event_type=event_type, actor_type=actor_type, actor_id=actor_id,
                      repository_id=repository_id, github_repository_id=github_repository_id,
                      installation_id=installation_id, target_type=target_type, target_id=target_id,
                      action=action, outcome=outcome, reason=reason, correlation_id=correlation_id,
                      related_event_id=related_event_id, policy_version=policy_version, tool=tool))


def delivery_reference(value):
    try:
        return UUID(value)
    except ValueError:
        return None
