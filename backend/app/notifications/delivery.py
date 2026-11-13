"""Bounded, database-owned claims for review email delivery."""

from datetime import timedelta
from hashlib import sha256
import hmac
import json
import logging
from random import random
from time import monotonic

from sqlalchemy import or_, select

from app.auth.providers import ClerkProvider, InvalidToken, ProviderUnavailable
from app.config import get_auth_settings
from app.github.access import accessible_repositories, active_connections, user_token
from app.github.routes import get_github_service
from app.github.service import GitHubError
from app.governance.audit import Event, record
from app.governance.retention import database_now
from app.models import MonitoredRepository, NotificationPreference, Review, ReviewEmail, User
from app.notifications.provider import Submission, message, provider_for, settings
from app.reviews.recovery import utc

logger = logging.getLogger(__name__)
CLAIM_LEASE = timedelta(seconds=180)
DISPATCH_LEASE = timedelta(seconds=90)
ACTIVE = ("pending", "sending")


def due(now):
    return (ReviewEmail.state.in_(ACTIVE), ReviewEmail.next_attempt_at <= now)


def due_ids(db, limit=25):
    now = database_now(db)
    rows = list(db.scalars(select(ReviewEmail).where(
        *due(now), or_(ReviewEmail.dispatch_after.is_(None), ReviewEmail.dispatch_after <= now),
    ).order_by(ReviewEmail.next_attempt_at, ReviewEmail.id).limit(limit).with_for_update(skip_locked=True)))
    for row in rows:
        row.dispatch_after = now + DISPATCH_LEASE
    db.commit()
    return [row.id for row in rows]


def finish(db, row, result, now):
    row.state = result.state
    row.reason = result.reason
    row.next_attempt_at = None
    row.dispatch_after = None
    row.payload_digest = None
    if result.state == "accepted":
        row.accepted_at = now
        row.provider_message_id = result.message_id
        row.possibly_accepted = False
    if result.state == "ambiguous":
        row.possibly_accepted = True
    event = {
        "accepted": Event.EMAIL_ACCEPTED, "failed": Event.EMAIL_FAILED,
        "ambiguous": Event.EMAIL_FAILED, "suppressed": Event.EMAIL_SUPPRESSED,
    }[row.state]
    outcome = {"accepted": "succeeded", "suppressed": "blocked"}.get(row.state, "failed")
    record(db, event, target_id=row.review_id, correlation_id=row.id, outcome=outcome, reason=row.reason)
    db.commit()
    log_state(row, now)


def log_state(row, now):
    logger.info("Review email notification_id=%s review_id=%s event=%s state=%s attempts=%d reason=%s age_seconds=%d",
                row.id, row.review_id, row.event, row.state, row.attempt_count, row.reason,
                int((now - utc(row.created_at)).total_seconds()))


def stop(db, row, state, reason, now):
    finish(db, row, Submission("ambiguous" if row.possibly_accepted else state, reason), now)


def settle(db, row, config, provider, result, now):
    row.possibly_accepted |= result.state in {"uncertain", "ambiguous"}
    if result.state == "accepted":
        finish(db, row, result, now)
    elif result.state in {"retry", "uncertain"} and (not row.possibly_accepted or provider.idempotent):
        backoff = min(config.max_delay, config.base_delay * 2 ** (row.attempt_count - 1))
        next_at = now + timedelta(seconds=backoff * (1 - config.jitter * random() / 100))
        if result.retry_after is not None:
            next_at = max(next_at, result.retry_after)
        if (row.attempt_count < config.attempts
                and next_at < utc(row.created_at) + timedelta(seconds=config.max_age)):
            row.state = "pending"
            row.reason = result.reason
            row.next_attempt_at = next_at
            row.dispatch_after = None
            db.commit()
            log_state(row, now)
        else:
            stop(db, row, "failed", "retry_exhausted", now)
    else:
        stop(db, row, "failed", result.reason, now)


def verified_email(user):
    try:
        config = get_auth_settings()
    except ValueError:
        raise ProviderUnavailable() from None
    if config.provider != "clerk" or not user.auth_subject or user.auth_provider != config.issuer:
        raise InvalidToken()
    email = ClerkProvider(config).verified_primary_identity(user.auth_subject).email
    if email != user.email.lower():
        raise InvalidToken()
    return email


def preference_allows(db, user_id, repository_id, event):
    pref = db.get(NotificationPreference, user_id, populate_existing=True)
    return bool(pref and pref.enabled and getattr(pref, event) and db.scalar(select(MonitoredRepository.id).where(
        MonitoredRepository.user_id == user_id, MonitoredRepository.repository_id == repository_id,
        MonitoredRepository.is_active.is_(True), MonitoredRepository.policy_enabled.is_(True),
    )))


def has_grant(db, user_id, repository):
    connections = active_connections(db, user_id=user_id, repository_id=repository.id)
    for connection in connections:
        service = get_github_service()
        service.request_budget = 25
        service.request_deadline = monotonic() + 25
        token = user_token(db, service, connection)
        if repository.github_repository_id in accessible_repositories(
                db, service, connection, {repository.github_repository_id}, token):
            return True
    return False


def locked_context(db, identity):
    candidate = db.get(ReviewEmail, identity)
    if candidate is None:
        return None, None, None
    # Governance locks the review before deleting its dependent outbox rows.
    # Account settings and local disconnects serialize on the user row.
    user = db.scalar(select(User).where(User.id == candidate.user_id).with_for_update(key_share=True)
                     .execution_options(populate_existing=True))
    review = db.scalar(select(Review).where(Review.id == candidate.review_id).with_for_update())
    row = db.scalar(select(ReviewEmail).where(ReviewEmail.id == identity)
                    .with_for_update().execution_options(populate_existing=True))
    return user, review, row


def eligible(db, user, review, row, now):
    if review.pull_request.reviews_purged_at is not None:
        stop(db, row, "suppressed", "review_unavailable", now)
        return False
    if not preference_allows(db, user.id, review.pull_request.repository_id, row.event):
        stop(db, row, "suppressed", "subscription_or_preference", now)
        return False
    return True


def deliver(db, identity):
    user, review, row = locked_context(db, identity)
    now = database_now(db)
    if (not user or not review or not row or row.state not in ACTIVE or row.next_attempt_at is None
            or utc(row.next_attempt_at) > now):
        return
    config = settings()
    if config is None or row.provider != config.provider:
        stop(db, row, "suppressed", "provider_disabled", now)
        return
    provider = provider_for(config)
    if row.possibly_accepted and not provider.idempotent:
        stop(db, row, "failed", "acceptance_unknown", now)
        return
    if (row.attempt_count >= config.attempts
            or now >= utc(row.created_at) + timedelta(seconds=config.max_age)):
        stop(db, row, "failed", "retry_exhausted", now)
        return
    if not eligible(db, user, review, row, now):
        return
    if row.state == "sending":
        record(db, Event.EMAIL_RECOVERED, target_id=row.review_id, correlation_id=row.id, outcome="recorded")
    row.attempt_count += 1
    row.last_attempt_at = now
    try:
        email = verified_email(user)
    except InvalidToken:
        stop(db, row, "suppressed", "email_unverified", now)
        return
    except ProviderUnavailable:
        settle(db, row, config, provider, Submission("retry", "identity_unavailable"), now)
        return

    payload = message(config, email, review.id, row.event)
    digest = hmac.new(config.api_key.encode(), json.dumps(payload, sort_keys=True).encode(), sha256).hexdigest()
    previously_uncertain = row.possibly_accepted
    if previously_uncertain and row.payload_digest != digest:
        stop(db, row, "failed", "delivery_payload_changed", now)
        return
    # The durable marker precedes external submission. A crash on either side
    # of the HTTP call is conservatively treated as possible acceptance.
    row.payload_digest = digest
    row.possibly_accepted = True
    row.state = "sending"
    deadline = now + CLAIM_LEASE
    row.next_attempt_at = deadline
    db.commit()
    logger.info("Review email attempt notification_id=%s review_id=%s event=%s attempt=%d",
                identity, row.review_id, row.event, row.attempt_count)

    user, review, row = locked_context(db, identity)
    now = database_now(db)
    if not row or not user or not review or row.state != "sending" or utc(row.next_attempt_at) != deadline:
        return
    if now >= deadline or now >= utc(row.created_at) + timedelta(seconds=config.max_age):
        row.possibly_accepted = previously_uncertain
        stop(db, row, "failed", "retry_exhausted", now)
        return
    row.possibly_accepted = previously_uncertain
    if not eligible(db, user, review, row, now):
        return
    try:
        authorized = has_grant(db, user.id, review.pull_request.repository)
    except GitHubError as exc:
        if (exc.status_code in {401, 403, 404} and exc.health != "rate_limit"
                or exc.health == "disconnected"):
            stop(db, row, "suppressed", "missing_grant", now)
        else:
            settle(db, row, config, provider,
                   Submission("retry", "authorization_unavailable", retry_after=exc.retry_after), now)
        return
    now = database_now(db)
    if not authorized:
        stop(db, row, "suppressed", "missing_grant", now)
        return
    if now >= deadline or now >= utc(row.created_at) + timedelta(seconds=config.max_age):
        stop(db, row, "failed", "retry_exhausted", now)
        return
    result = provider.send(payload, str(identity))
    settle(db, row, config, provider, result, database_now(db))
