"""Record notification intents in the transaction that commits a review outcome."""

import logging

from sqlalchemy import func, literal, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.models import MonitoredRepository, NotificationPreference, PullRequest, ReviewEmail, ReviewStatus
from app.notifications.provider import settings

logger = logging.getLogger(__name__)
EVENTS = {ReviewStatus.COMPLETED: "completed", ReviewStatus.PARTIAL: "partial", ReviewStatus.FAILED: "failed"}


def record_outcome(db, review, now):
    event = EVENTS.get(review.status)
    if event is None:
        return 0
    # from_select evaluates the UUID column default once for the whole statement.
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        recipients = select(func.gen_random_uuid())
        insert = pg_insert
    else:
        recipients = select(func.lower(func.hex(func.randomblob(16))))
        insert = sqlite_insert
    config = settings()
    recipients = recipients.add_columns(
        literal(review.id), NotificationPreference.user_id, literal(event), literal(now),
        literal(config.provider if config else "off"),
    ).select_from(NotificationPreference).join(
        MonitoredRepository, MonitoredRepository.user_id == NotificationPreference.user_id,
    ).join(PullRequest, PullRequest.repository_id == MonitoredRepository.repository_id).where(
        PullRequest.id == review.pull_request_id, PullRequest.reviews_purged_at.is_(None),
        MonitoredRepository.is_active.is_(True), MonitoredRepository.policy_enabled.is_(True),
        NotificationPreference.enabled.is_(True), getattr(NotificationPreference, event).is_(True),
    )
    statement = insert(ReviewEmail).from_select(
        ["id", "review_id", "user_id", "event", "next_attempt_at", "provider"], recipients,
    ).on_conflict_do_nothing(index_elements=["review_id", "event", "user_id"]).returning(ReviewEmail.id)
    return len(db.execute(statement).all())


def commit_outcomes(db, reviews, now):
    counts = [(review.id, EVENTS.get(review.status), record_outcome(db, review, now)) for review in reviews]
    db.commit()
    created = False
    for review_id, event, count in counts:
        if count:
            created = True
            logger.info("Review email intents review_id=%s event=%s count=%s", review_id, event, count)
    if created:
        from app.notifications.tasks import dispatch_email

        try:
            dispatch_email.apply_async(expires=60)
        except Exception:
            logger.warning("Review email dispatch unavailable")
