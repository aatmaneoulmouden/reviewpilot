"""Database-backed, idempotent lifecycle for background review runs."""

from datetime import datetime, timedelta, timezone
import logging
from uuid import UUID

from sqlalchemy import update, select, or_, func

from app.celery_app import celery_app
from app.database import SessionLocal
from app.models import Review, ReviewFinding, ReviewStatus
from app.reviews.provider import ProviderRequestError
from app.reviews.service import process_pull_request_review
from app.reviews.results import ERRORS, ProcessingOutcome, ReviewProcessingError
from app.security.screening import screen_model
from app.validation.service import build_report

SAFE_REVIEW_ERROR = "Pull request review processing failed."
logger = logging.getLogger(__name__)


@celery_app.task(name="app.reviews.tasks.review_pull_request", time_limit=300, soft_time_limit=270)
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
                safe_outcome = screen_model(outcome.model_copy(update={"validation": None}))
                if any(
                    finding.file_path != safe.file_path for finding, safe in
                    zip(outcome.output.findings, safe_outcome.output.findings, strict=True)
                ):
                    raise ValueError("Screening changed a validated code reference")
                outcome = safe_outcome.model_copy(update={"validation": outcome.validation})
            except Exception:
                raise ReviewProcessingError("screening") from None
            if outcome.output.commit_sha != commit_sha or review.commit_sha != commit_sha:
                raise ReviewProcessingError("output")
            if review.summary is not None or review.analysis_provenance is not None or review.findings or review.validation_report is not None:
                raise ReviewProcessingError("output")
            review.summary = outcome.output.summary
            review.analysis_provenance = outcome.provenance.model_dump(mode="json")
            findings = [ReviewFinding(review_id=identity, **finding.model_dump())
                        for finding in outcome.output.findings]
            db.add_all(findings)
            try:
                # Validate all writes before staging Completed; commit is atomic.
                db.flush()
                if outcome.validation is not None:
                    snapshot = outcome.validation.snapshot
                    if (snapshot.review_id != identity
                            or snapshot.repository_id != review.pull_request.repository.github_repository_id):
                        raise ReviewProcessingError("output")
                    review.validation_report = build_report(outcome.validation, findings).model_dump(mode="json")
            except ReviewProcessingError:
                raise
            except Exception:
                raise ReviewProcessingError("persistence") from None
            completed = db.execute(update(Review).where(
                Review.id == identity, Review.status == ReviewStatus.RUNNING,
            ).values(status=ReviewStatus.COMPLETED, completed_at=datetime.now(timezone.utc),
                     error_message=None).returning(Review.id)).scalar_one_or_none()
            if completed is None:
                raise ReviewProcessingError("attempt")
            try:
                db.commit()
                logger.info("Review completed review_id=%s", identity)
            except Exception:
                raise ReviewProcessingError("persistence") from None
        except Exception as exc:
            code = exc.code if isinstance(exc, ReviewProcessingError) else "processing"
            message = ERRORS[code]
            logger.warning("Review failed review_id=%s error_category=%s", identity, code)
            if isinstance(exc, ProviderRequestError):
                logger.warning("OpenAI request failed review_id=%s %s", identity, exc.diagnostics)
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


DISPATCH_LEASE_SECONDS = 60
STALLED_REVIEW_SECONDS = 900


def publish_review(db, identity) -> bool:
    """Lease before publication; a lost acknowledgment is safe to republish later."""
    now = db.scalar(select(func.now())).replace(tzinfo=timezone.utc)
    claimed = db.execute(update(Review).where(
        Review.id == identity, Review.status == ReviewStatus.QUEUED,
        or_(Review.dispatch_after.is_(None), Review.dispatch_after <= now),
    ).values(dispatch_after=now + timedelta(seconds=DISPATCH_LEASE_SECONDS))
      .returning(Review.id).execution_options(synchronize_session=False)).scalar_one_or_none()
    db.commit()
    if claimed is None:
        return False
    try:
        review_pull_request.delay(str(identity))
    except Exception:
        db.execute(update(Review).where(
            Review.id == identity, Review.status == ReviewStatus.QUEUED,
        ).values(dispatch_after=None))
        db.commit()
        raise RuntimeError("Review queue is temporarily unavailable") from None
    return True


@celery_app.task(name="app.reviews.tasks.recover_reviews")
def recover_reviews() -> None:
    """Bounded batches; never reset a paid attempt or replay a Running review."""
    try:
        with SessionLocal() as db:
            now = db.scalar(select(func.now())).replace(tzinfo=timezone.utc)
            stale = list(db.scalars(select(Review.id).where(
                Review.status == ReviewStatus.RUNNING,
                Review.started_at < now - timedelta(seconds=STALLED_REVIEW_SECONDS),
            ).limit(100)))
            if stale:
                db.execute(update(Review).where(
                    Review.id.in_(stale), Review.status == ReviewStatus.RUNNING,
                ).values(status=ReviewStatus.FAILED, completed_at=now,
                         error_code="abandoned", error_message=ERRORS["abandoned"]))
                db.commit()
                logger.info("Stale reviews recovered count=%s", len(stale))
            queued = list(db.scalars(select(Review.id).where(
                Review.status == ReviewStatus.QUEUED,
                or_(Review.dispatch_after.is_(None), Review.dispatch_after <= now),
            ).order_by(Review.created_at).limit(100)))
            db.commit()
            for identity in queued:
                publish_review(db, identity)
    except Exception:
        raise RuntimeError(ERRORS["persistence"]) from None
