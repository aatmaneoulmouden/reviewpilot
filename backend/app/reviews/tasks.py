"""Database-backed, idempotent lifecycle for background review runs."""

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import update

from app.celery_app import celery_app
from app.database import SessionLocal
from app.models import Review, ReviewStatus
from app.reviews.service import process_pull_request_review

SAFE_REVIEW_ERROR = "Pull request review processing failed."


@celery_app.task(name="app.reviews.tasks.review_pull_request")
def review_pull_request(review_id: str) -> None:
    try:
        identity = UUID(str(review_id))
    except (ValueError, TypeError, AttributeError):
        return

    with SessionLocal() as db:
        # A conditional write claims the row across workers without keeping a
        # database lock/transaction open throughout long-running processing.
        claimed = db.execute(update(Review).where(
            Review.id == identity, Review.status == ReviewStatus.QUEUED,
        ).values(status=ReviewStatus.RUNNING, started_at=datetime.now(timezone.utc),
                 completed_at=None, error_message=None).returning(Review.id)).scalar_one_or_none()
        db.commit()
        if claimed is None:
            # Missing, Running, Completed, and Failed rows are safe no-ops.
            return

        try:
            review = db.get(Review, identity)
            if review is None:
                return
            process_pull_request_review(db, review)
            review.status = ReviewStatus.COMPLETED
            review.completed_at = datetime.now(timezone.utc)
            review.error_message = None
            db.commit()
        except Exception:
            db.rollback()
            db.execute(update(Review).where(
                Review.id == identity, Review.status == ReviewStatus.RUNNING,
            ).values(status=ReviewStatus.FAILED, completed_at=datetime.now(timezone.utc),
                     error_message=SAFE_REVIEW_ERROR))
            db.commit()
            # Exception text can contain tokens, URLs, payloads, or SQL parameters.
            # Keep both Celery results/logs and persisted errors controlled.
            raise RuntimeError(SAFE_REVIEW_ERROR) from None
