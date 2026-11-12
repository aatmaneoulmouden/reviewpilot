"""Atomic PostgreSQL installation admission at the paid HTTP boundary."""
from datetime import datetime, timedelta, timezone
import logging

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.config import get_review_protection_settings
from app.models import AIQuotaOwner, AIReviewAttempt, Review, ReviewStatus
from app.reviews.results import ReviewProcessingError

logger = logging.getLogger(__name__)
# A prefork task is killed at 300s; its abandoned HTTP slot expires later.
PAID_LEASE_SECONDS = 600


def lock_owner(db: Session, installation_id: int) -> datetime:
    dialect = db.get_bind().dialect.name
    insert = {"postgresql": pg_insert, "sqlite": sqlite_insert}.get(dialect)
    if insert is None:
        raise ReviewProcessingError("quota_storage")
    # Upsert + UPDATE serializes even first-time owners, across processes.
    db.execute(insert(AIQuotaOwner).values(installation_id=installation_id)
               .on_conflict_do_nothing(index_elements=["installation_id"]))
    db.execute(update(AIQuotaOwner).where(AIQuotaOwner.installation_id == installation_id)
               .values(lock_version=0))
    # PostgreSQL now() is transaction-start time, possibly before a lock wait.
    # Use wall time after acquiring the owner lock so leases/windows cannot be backdated.
    clock = func.clock_timestamp() if dialect == "postgresql" else func.current_timestamp()
    now = db.scalar(select(clock))
    now = now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)
    return now


def check_capacity(db: Session, installation_id: int, now: datetime, *, include_pending: bool = False, include_all_pending: bool = False) -> None:
    settings = get_review_protection_settings()
    start = datetime.fromtimestamp(
        int(now.timestamp()) // settings.quota_window_seconds * settings.quota_window_seconds,
        timezone.utc,
    )
    used = db.scalar(select(func.count()).select_from(AIReviewAttempt).where(
        AIReviewAttempt.installation_id == installation_id, AIReviewAttempt.attempted_at >= start,
    ))
    active = db.scalar(select(func.count()).select_from(AIReviewAttempt).where(
        AIReviewAttempt.installation_id == installation_id,
        AIReviewAttempt.released_at.is_(None), AIReviewAttempt.expires_at > now,
    ))
    # Manual admissions share this owner lock with paid reservations. Pending
    # rows hold admission capacity without counting as a billable invocation.
    if include_pending:
        pending = db.scalar(select(func.count()).select_from(Review).where(
            Review.quota_installation_id == installation_id,
            *([] if include_all_pending else [Review.retry_of_review_id.is_not(None)]),
            Review.status.in_((ReviewStatus.QUEUED, ReviewStatus.RUNNING)),
            ~select(AIReviewAttempt.review_id).where(AIReviewAttempt.review_id == Review.id).exists(),
        ))
        used += pending
        active += pending
    if used >= settings.quota_limit:
        raise ReviewProcessingError("quota")
    if active >= settings.max_concurrent:
        raise ReviewProcessingError("concurrency")


def check_retry_capacity(db: Session, installation_id: int, *, include_all_pending=False) -> None:
    check_capacity(db, installation_id, lock_owner(db, installation_id), include_pending=True,
                   include_all_pending=include_all_pending)


def reserve_invocation(db: Session, review: Review, installation_id: int) -> None:
    if review.quota_installation_id not in (None, installation_id):
        raise ReviewProcessingError("authorization")
    now = lock_owner(db, installation_id)
    current = db.scalar(select(Review).where(Review.id == review.id).with_for_update()
                        .execution_options(populate_existing=True))
    if current is None or current.status != ReviewStatus.RUNNING:
        raise ReviewProcessingError("attempt")
    if db.get(AIReviewAttempt, review.id) is not None:
        raise ReviewProcessingError("attempt")
    try:
        check_capacity(db, installation_id, now)
    except ReviewProcessingError as exc:
        logger.info("AI reservation denied review_id=%s installation_id=%s outcome=%s",
                    review.id, installation_id, exc.code)
        raise
    current.quota_installation_id = installation_id
    db.add(AIReviewAttempt(review_id=review.id, installation_id=installation_id,
                           attempted_at=now, expires_at=now + timedelta(seconds=PAID_LEASE_SECONDS)))
    db.commit()  # Durable consumption before any possibly billable HTTP send.
    logger.info("AI invocation reserved review_id=%s installation_id=%s", review.id, installation_id)


def release_invocation(db: Session, review_id) -> None:
    db.rollback()
    db.execute(update(AIReviewAttempt).where(
        AIReviewAttempt.review_id == review_id, AIReviewAttempt.released_at.is_(None),
    ).values(released_at=func.now()))
    db.commit()  # Usage is never refunded; only the concurrency slot is released.
