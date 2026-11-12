"""Recovery policy. All persisted diagnostic values come from controlled code."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
import os
from random import random

from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.models import AIReviewAttempt, Review, ReviewStatus
from app.reviews.results import ERRORS, ReviewProcessingError

logger = logging.getLogger(__name__)
STAGES = {"dispatch", "authorization", "diff", "context", "screening", "provider",
          "output", "persistence", "validation"}


def setting(name, default, low, high):
    value = int(os.environ.get("REVIEW_" + name, default))
    if not low <= value <= high:
        raise ValueError("Invalid review recovery configuration")
    return value


def utc(value):
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class Failure:
    code: str
    category: str
    retryable: bool = False
    retry_after: datetime | None = None


class TransientReviewError(ReviewProcessingError):
    def __init__(self, code, retry_after=None):
        super().__init__(code)
        self.retry_after = retry_after


def classify(exc, *, paid, stage):
    code = exc.code if isinstance(exc, ReviewProcessingError) else "processing"
    if paid and (code == "abandoned" or (code == "provider" and (
            getattr(exc, "diagnostics", {}).get("provider_category")
            in {"timeout", "transport_error", "service_error", None}
    )) or (stage == "provider" and code in {"processing", "persistence"})):
        return Failure(code, "ambiguous")
    if isinstance(exc, TransientReviewError):
        return Failure(code, "transient", not paid or stage == "validation", exc.retry_after)
    if isinstance(exc, OperationalError) or code in {"persistence", "quota_storage"}:
        return Failure(code, "transient", False)
    if code in {"authorization", "snapshot", "context", "screening", "configuration",
                "quota", "concurrency", "output", "attempt", "provider"}:
        return Failure(code, "permanent")
    return Failure(code, "unknown")


def max_age():
    return timedelta(seconds=setting("RETRY_MAX_AGE_SECONDS", 3600, 60, 86400))


def delay(retry_number, *, sample=random):
    base = setting("RETRY_BASE_SECONDS", 15, 1, 600)
    cap = setting("RETRY_MAX_SECONDS", 300, 1, 3600)
    jitter = setting("RETRY_JITTER_PERCENT", 25, 0, 100) / 100
    return timedelta(seconds=min(cap, base * 2 ** (retry_number - 1)) * (1 - jitter * sample()))


def running_row(db, identity, token):
    return db.scalar(select(Review).where(
        Review.id == identity, Review.status == ReviewStatus.RUNNING, Review.claim_token == token,
    ).with_for_update().execution_options(populate_existing=True))


def stage(review, name, now, *, status="running"):
    data = dict(review.recovery or {})
    stages = dict(data.get("stages", {}))
    old = data.get("stage")
    if old != name and old in stages and stages[old]["status"] == "running":
        stages[old] = {**stages[old], "status": "completed", "completed_at": now.isoformat()}
    details = dict(stages.get(name, {}))
    details.pop("next_retry_at", None)
    details.update(status=status, started_at=now.isoformat(),
                   first_started_at=details.get("first_started_at", now.isoformat()))
    stages[name] = details
    data.update(stage=name, stages=stages)
    review.recovery = data


def close_pending(stages, now):
    for name, details in stages.items():
        if details["status"] == "retry_scheduled":
            stages[name] = {**details, "status": "skipped", "completed_at": now.isoformat()}
            stages[name].pop("next_retry_at", None)


def finish(review, now):
    data = dict(review.recovery or {})
    stages = dict(data.get("stages", {}))
    name = data.get("stage")
    if name in stages:
        stages[name] = {**stages[name], "status": "completed",
                        "completed_at": now.isoformat()}
    close_pending(stages, now)
    data.update(stages=stages)
    data.pop("next_retry_at", None)
    review.recovery = data
    review.retry_at = None
    review.status = ReviewStatus.COMPLETED
    review.completed_at = now
    review.claim_token = None
    review.error_code = review.error_message = None


def record_failure(review, failure, now, *, allow_retry=True):
    data = dict(review.recovery or {})
    name = data.get("stage", "dispatch")
    stages = dict(data.get("stages", {}))
    details = dict(stages.get(name, {}))
    count = details.get("retry_count", 0)
    retry_at = None
    if (allow_retry and failure.retryable
            and count < setting("RETRY_MAX_PER_STAGE", 3, 0, 10)
            and data.get("total_retries", 0) < setting("RETRY_MAX_PER_REVIEW", 8, 0, 30)):
        candidate = now + delay(count + 1)
        if failure.retry_after is not None:
            candidate = max(candidate, failure.retry_after)
        if candidate <= utc(review.created_at) + max_age():
            retry_at = candidate
    details.update(category=failure.category, code=failure.code, completed_at=now.isoformat(),
                   first_failure_at=details.get("first_failure_at", now.isoformat()),
                   last_failure_at=now.isoformat())
    review.error_code = failure.code
    review.error_message = ERRORS[failure.code]
    review.claim_token = None
    if retry_at is not None:
        details.update(status="retry_scheduled", retry_count=count + 1, next_retry_at=retry_at.isoformat())
        data.update(next_retry_at=retry_at.isoformat(), total_retries=data.get("total_retries", 0) + 1)
        review.dispatch_after = review.retry_at = retry_at
        review.status = ReviewStatus.QUEUED
    else:
        review.retry_at = None
        partial = review.analysis_provenance is not None
        details.update(status="unavailable" if partial else "failed", retry_count=count)
        details.pop("next_retry_at", None)
        data.pop("next_retry_at", None)
        close_pending(stages, now)
        data["dead_letter"] = {"id": str(review.id), "stage": name, "category": failure.category, "code": failure.code,
                               "first_failure_at": details["first_failure_at"], "last_failure_at": now.isoformat(),
                               "retry_count": count, "reason": "retry_exhausted" if failure.retryable else failure.category,
                               "disposition": "closed" if partial else "manual_retry_requires_live_authorization"}
        review.status = ReviewStatus.PARTIAL if partial else ReviewStatus.FAILED
        review.completed_at = now
    stages[name] = details
    data.update(stage=name, stages=stages)
    review.recovery = data
    logger.info("Review recovery review_id=%s stage=%s category=%s code=%s retries=%s outcome=%s next_retry_at=%s",
                review.id, name, failure.category, failure.code, details["retry_count"], review.status.value, retry_at)
    return retry_at is not None


def paid_attempt(db, identity):
    return db.get(AIReviewAttempt, identity) is not None
