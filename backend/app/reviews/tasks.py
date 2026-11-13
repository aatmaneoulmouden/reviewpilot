"""Database-owned review claims and bounded recovery over Celery delivery."""

from datetime import datetime, timedelta, timezone
import logging
from uuid import UUID, uuid4

from sqlalchemy import update, select, or_, func

from app.celery_app import celery_app
from app.database import SessionLocal
from app.governance.audit import Event, record
from app.models import PullRequest, Review, ReviewFinding, ReviewStatus
from app.notifications.outbox import commit_outcomes
from app.reviews.provider import ProviderRequestError
from app.reviews.service import process_pull_request_review, resume_validation
from app.reviews.recovery import (Failure, classify, finish, max_age, paid_attempt, record_failure, running_row,
                                  setting, stage, utc)
from app.reviews.results import ERRORS, ProcessingOutcome, ReviewProcessingError
from app.reviews.versions import ensure_version, lock_repository
from app.security.screening import screen_model
from app.validation.service import build_report

SAFE_REVIEW_ERROR = "Pull request review processing failed."
logger = logging.getLogger(__name__)
DISPATCH_LEASE_SECONDS = 60
STALLED_REVIEW_SECONDS = 900


def clock(db):
    expression = func.clock_timestamp() if db.get_bind().dialect.name == "postgresql" else func.current_timestamp()
    return utc(db.scalar(select(expression)))


@celery_app.task(name="app.reviews.tasks.review_pull_request", time_limit=300, soft_time_limit=270)
def review_pull_request(review_id: str) -> None:
    try:
        identity = UUID(str(review_id))
    except (ValueError, TypeError, AttributeError):
        return
    try:
        _run_review(identity)
    except Exception as exc:
        message = str(exc) if isinstance(exc, RuntimeError) and str(exc) in ERRORS.values() else ERRORS["persistence"]
        raise RuntimeError(message) from None


def store_analysis(db, review, outcome, commit_sha):
    if not isinstance(outcome, ProcessingOutcome):
        raise ReviewProcessingError("output")
    outcome = ProcessingOutcome.model_validate_json(outcome.model_dump_json())
    try:
        safe = screen_model(outcome.model_copy(update={"validation": None}))
        if any(original.file_path != screened.file_path for original, screened in
               zip(outcome.output.findings, safe.output.findings, strict=True)):
            raise ValueError()
    except Exception:
        raise ReviewProcessingError("screening") from None
    if (outcome.output.commit_sha != commit_sha or review.commit_sha != commit_sha
            or review.summary is not None or review.analysis_provenance is not None
            or review.findings or review.validation_report is not None):
        raise ReviewProcessingError("output")
    review.summary = safe.output.summary
    review.analysis_provenance = safe.provenance.model_dump(mode="json")
    findings = [ReviewFinding(review_id=review.id, source_anchor=safe.finding_anchors.get(finding.file_path),
                              **finding.model_dump()) for finding in safe.output.findings]
    db.add_all(findings)
    db.flush()
    db.expire(review, ["findings"])


def _run_review(identity: UUID) -> None:
    with SessionLocal() as db:
        token = str(uuid4())
        now = clock(db)
        claimed = db.execute(update(Review).where(
            Review.id == identity, Review.status == ReviewStatus.QUEUED,
            or_(Review.retry_at.is_(None),
                (Review.retry_at <= now) & (Review.created_at >= now - max_age())),
        ).values(status=ReviewStatus.RUNNING, claim_token=token, started_at=now,
                 completed_at=None, retry_at=None, error_message=None, error_code=None)
          .returning(Review.id)).scalar_one_or_none()
        db.commit()
        if claimed is None:
            return
        active_stage = "authorization"

        def advance(name, *, pin=None):
            nonlocal active_stage
            active_stage = name
            legacy_repo = db.scalar(select(PullRequest.repository_id).join(Review).where(
                Review.id == identity, Review.version_id.is_(None))) if pin is not None else None
            if legacy_repo is not None:
                # Follow admission's lock order. A worker can establish the
                # attempt's version, but cannot change the current selection.
                lock_repository(db, legacy_repo)
            row = running_row(db, identity, token)
            if row is None:
                raise ReviewProcessingError("attempt")
            if pin is not None:
                if row.pinned_base_sha not in (None, pin):
                    raise ReviewProcessingError("snapshot")
                row.pinned_base_sha = pin
                if legacy_repo is not None and row.version_id is None:
                    version = ensure_version(db, row.pull_request_id, row.commit_sha, pin, created_at=row.created_at)
                    row.version_id = version.id
            stage(row, name, clock(db))
            db.commit()

        def checkpoint(outcome):
            nonlocal active_stage
            active_stage = "persistence"
            row = running_row(db, identity, token)
            if row is None:
                raise ReviewProcessingError("attempt")
            store_analysis(db, row, outcome, commit_sha)
            stage(row, "validation", clock(db))
            db.commit()
            active_stage = "validation"

        try:
            review = db.get(Review, identity)
            commit_sha = review.commit_sha
            def audit_tool(tool, correlation_id, status):
                if status is None and running_row(db, identity, token) is None:
                    raise ReviewProcessingError("attempt")
                event = (Event.TOOL_STARTED if status is None else
                         Event.TOOL_COMPLETED if status == "completed" else Event.TOOL_FAILED)
                fields = dict(repository_id=review.pull_request.repository_id, target_id=identity,
                              installation_id=review.quota_installation_id, correlation_id=correlation_id,
                              tool=tool, reason=status,
                              outcome="recorded" if status is None else "succeeded" if status == "completed" else "failed")
                if db.get_bind().dialect.name == "postgresql":
                    # An independent append keeps the live grant and worker
                    # claim locked across the isolated execution boundary.
                    with SessionLocal() as audit_db:
                        record(audit_db, event, **fields)
                        audit_db.commit()
                else:
                    record(db, event, **fields)
                    db.flush()

            db.info["review_validation_audit"] = audit_tool
            if review.analysis_provenance is not None:
                advance("validation")
                execution = resume_validation(db, review)
            else:
                # The service uses these callbacks at safe, pre-egress boundaries.
                db.info.update(review_stage=advance, review_checkpoint=checkpoint)
                outcome = process_pull_request_review(db, review)
                if not isinstance(outcome, ProcessingOutcome):
                    raise ReviewProcessingError("output")
                execution = outcome.validation

            if review.commit_sha != commit_sha:
                raise ReviewProcessingError("output")
            active_stage = "persistence"
            row = running_row(db, identity, token)
            if row is None:
                raise ReviewProcessingError("attempt")
            if row.analysis_provenance is None:
                store_analysis(db, row, outcome, commit_sha)
            if execution is not None:
                snapshot = execution.snapshot
                if (snapshot.review_id != identity or snapshot.commit_sha != commit_sha
                        or snapshot.base_sha != row.analysis_provenance["base_sha"]
                        or snapshot.repository_id != row.pull_request.repository.github_repository_id):
                    raise ReviewProcessingError("output")
                report = build_report(execution, row.findings).model_dump(mode="json")
            now = clock(db)
            if execution is not None and execution.status in {"unavailable", "incomplete"}:
                if (row.recovery or {}).get("stage") != "validation":
                    stage(row, "validation", now)
                transient = execution.reason == "executor_unavailable" and not execution.runs
                scheduled = record_failure(row, Failure("validation", "transient" if transient else "unknown",
                                                        transient), now)
                if not scheduled:
                    row.validation_report = report
            else:
                if execution is not None:
                    row.validation_report = report
                    if execution.status in {"disabled", "not_applicable"}:
                        stage(row, "validation", now, status="skipped")
                stage(row, "persistence", now)
                finish(row, now)
            commit_outcomes(db, [row], now)
            logger.info("Review outcome review_id=%s status=%s processing_ms=%s",
                        identity, row.status.value, int((now - utc(row.started_at)).total_seconds() * 1000))
        except Exception as exc:
            db.rollback()
            try:
                row = running_row(db, identity, token)
                if row is None:
                    return
                if active_stage == "persistence" and not isinstance(exc, ReviewProcessingError):
                    exc = ReviewProcessingError("persistence")
                failure = classify(exc, paid=paid_attempt(db, identity), stage=active_stage)
                now = clock(db)
                if (row.recovery or {}).get("stage") != active_stage:
                    stage(row, active_stage, now)
                scheduled = record_failure(row, failure, now)
                commit_outcomes(db, [row], now)
            except Exception:
                db.rollback()
                raise RuntimeError(ERRORS["persistence"]) from None
            if isinstance(exc, ProviderRequestError):
                logger.warning("OpenAI request failed review_id=%s %s", identity, exc.diagnostics)
            if not scheduled:
                logger.warning("Review failed review_id=%s error_category=%s", identity, failure.code)
                raise RuntimeError(ERRORS[failure.code]) from None


def publish_review(db, identity) -> bool:
    """Lease before publication; a lost acknowledgment is safe to republish."""
    now = clock(db)
    # The committed deadline fences this publisher from later lease owners.
    lease = now + timedelta(seconds=DISPATCH_LEASE_SECONDS)
    claimed = db.execute(update(Review).where(
        Review.id == identity, Review.status == ReviewStatus.QUEUED,
        or_(Review.retry_at.is_(None), Review.retry_at <= now),
        or_(Review.dispatch_after.is_(None), Review.dispatch_after <= now),
    ).values(dispatch_after=lease).returning(Review.id)
      .execution_options(synchronize_session=False)).scalar_one_or_none()
    db.commit()
    if claimed is None:
        return False
    try:
        review_pull_request.delay(str(identity))
    except Exception:
        row = db.scalar(select(Review).where(
            Review.id == identity, Review.status == ReviewStatus.QUEUED, Review.dispatch_after == lease,
        ).with_for_update().execution_options(populate_existing=True))
        if row is not None:
            now = clock(db)
            stage(row, "dispatch", now)
            record_failure(row, Failure("dispatch", "transient", True), now)
            commit_outcomes(db, [row], now)
        else:
            db.commit()
        raise RuntimeError("Review queue is temporarily unavailable") from None
    return True


@celery_app.task(name="app.reviews.tasks.recover_reviews", time_limit=55, soft_time_limit=50)
def recover_reviews() -> None:
    try:
        with SessionLocal() as db:
            now = clock(db)
            stale = db.scalars(select(Review).where(
                Review.status == ReviewStatus.RUNNING,
                Review.started_at < now - timedelta(seconds=STALLED_REVIEW_SECONDS),
            ).limit(100).with_for_update(skip_locked=True)).all()
            for row in stale:
                if not (row.recovery or {}).get("stage"):
                    stage(row, "authorization", now)
                paid = paid_attempt(db, row.id)
                failure = classify(ReviewProcessingError("abandoned"), paid=paid and row.analysis_provenance is None,
                                   stage=row.recovery["stage"])
                record_failure(row, failure, now, allow_retry=False)
            # A lost broker message can leave a successful publish lease with no
            # worker claim. The same review age bound applies to this path.
            expired = db.scalars(select(Review).where(
                Review.status == ReviewStatus.QUEUED,
                Review.created_at < now - max_age(),
                or_(Review.dispatch_after.is_(None), Review.dispatch_after <= now),
            ).limit(100).with_for_update(skip_locked=True)).all()
            for row in expired:
                name = (row.recovery or {}).get("stage", "dispatch")
                if name == "dispatch" or row.retry_at is None:
                    stage(row, "dispatch", now)
                    failure = Failure("dispatch", "transient", True)
                else:
                    details = row.recovery["stages"][name]
                    failure = Failure(details["code"], details["category"], True)
                record_failure(row, failure, now, allow_retry=False)
            commit_outcomes(db, [*stale, *expired], now)
            queued = list(db.scalars(select(Review.id).where(
                Review.status == ReviewStatus.QUEUED,
                or_(Review.retry_at.is_(None), Review.retry_at <= now),
                or_(Review.dispatch_after.is_(None), Review.dispatch_after <= now),
            ).order_by(Review.created_at, Review.id)
              .limit(setting("DISPATCH_BATCH", 25, 1, 100))))
            db.commit()
            for identity in queued:
                try:
                    publish_review(db, identity)
                except RuntimeError:
                    # A broker-wide outage should not spend the entire pass on
                    # publish timeouts. The failed row is durably rescheduled.
                    break
    except Exception:
        raise RuntimeError(ERRORS["persistence"]) from None


@celery_app.task(name="app.reviews.tasks.reconcile_reviews", time_limit=60, soft_time_limit=50)
def reconcile_reviews():
    from app.reviews.reconciliation import reconcile

    try:
        with SessionLocal() as db:
            reconcile(db, clock)
    except Exception:
        raise RuntimeError("Review reconciliation is temporarily unavailable.") from None


@celery_app.task(name="app.reviews.tasks.enforce_retention", time_limit=120, soft_time_limit=105, ignore_result=True)
def enforce_retention():
    from app.governance.retention import run_retention

    try:
        with SessionLocal() as db:
            summary = run_retention(db)
            logger.info("Review retention candidates=%d deleted=%d failed=%d skipped=%d",
                        summary["candidates"], summary["deleted"], summary["failed"], summary["skipped"])
    except Exception:
        raise RuntimeError("Review retention is temporarily unavailable.") from None
