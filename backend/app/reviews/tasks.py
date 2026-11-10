"""Database-backed, idempotent lifecycle for background review runs."""

from datetime import datetime, timezone
import logging
from uuid import UUID

from sqlalchemy import update

from app.celery_app import celery_app
from app.database import SessionLocal
from app.models import Review, ReviewFinding, ReviewStatus
from app.reviews.service import process_pull_request_review
from app.reviews.results import ERRORS, ProcessingOutcome, ReviewProcessingError
from app.security.screening import screen_model

SAFE_REVIEW_ERROR = "Pull request review processing failed."
logger = logging.getLogger(__name__)


@celery_app.task(name="app.reviews.tasks.review_pull_request")
def review_pull_request(review_id: str) -> None:
    try:
        identity = UUID(str(review_id))
    except (ValueError, TypeError, AttributeError):
        return

    try:
        _run_review(identity)
    except Exception as exc:
        # Also sanitize failures opening a session, claiming, or recording failure.
        message = str(exc) if isinstance(exc, RuntimeError) and str(exc) in ERRORS.values() else ERRORS["persistence"]
        raise RuntimeError(message) from None


def _run_review(identity: UUID) -> None:
    with SessionLocal() as db:
        # A conditional write claims the row across workers without keeping a
        # database lock/transaction open throughout long-running processing.
        claimed = db.execute(update(Review).where(
            Review.id == identity, Review.status == ReviewStatus.QUEUED,
        ).values(status=ReviewStatus.RUNNING, started_at=datetime.now(timezone.utc),
                 completed_at=None, error_message=None, error_code=None).returning(Review.id)).scalar_one_or_none()
        db.commit()
        if claimed is None:
            # Missing, Running, Completed, and Failed rows are safe no-ops.
            return

        try:
            review = db.get(Review, identity)
            if review is None:
                return
            commit_sha = review.commit_sha
            outcome = process_pull_request_review(db, review)
            # None, mocks and placeholder returns cannot attest to real analysis.
            if not isinstance(outcome, ProcessingOutcome):
                raise ReviewProcessingError("output")
            outcome = ProcessingOutcome.model_validate_json(outcome.model_dump_json())
            try:
                outcome = screen_model(outcome)
            except Exception:
                raise ReviewProcessingError("screening") from None
            if outcome.output.commit_sha != commit_sha or review.commit_sha != commit_sha:
                raise ReviewProcessingError("output")
            if review.summary is not None or review.analysis_provenance is not None or review.findings:
                raise ReviewProcessingError("output")
            review.summary = outcome.output.summary
            review.analysis_provenance = outcome.provenance.model_dump(mode="json")
            for finding in outcome.output.findings:
                db.add(ReviewFinding(review_id=identity, **finding.model_dump()))
            try:
                # Validate all writes before staging Completed; commit is atomic.
                db.flush()
            except Exception:
                raise ReviewProcessingError("persistence") from None
            review.status = ReviewStatus.COMPLETED
            review.completed_at = datetime.now(timezone.utc)
            review.error_message = None
            try:
                db.commit()
            except Exception:
                raise ReviewProcessingError("persistence") from None
        except Exception as exc:
            code = exc.code if isinstance(exc, ReviewProcessingError) else "processing"
            message = ERRORS[code]
            logger.warning("Review failed review_id=%s error_category=%s", identity, code)
            db.rollback()
            try:
                db.execute(update(Review).where(
                    Review.id == identity, Review.status == ReviewStatus.RUNNING,
                ).values(status=ReviewStatus.FAILED, completed_at=datetime.now(timezone.utc),
                         error_message=message, error_code=code))
                db.commit()
            except Exception:
                db.rollback()
                # If even the failure cannot be persisted, never expose DB details.
                raise RuntimeError(ERRORS["persistence"]) from None
            # Exception text can contain tokens, URLs, payloads, or SQL parameters.
            # Keep both Celery results/logs and persisted errors controlled.
            raise RuntimeError(message) from None
