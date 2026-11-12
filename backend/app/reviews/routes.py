"""Persisted review reports scoped to the user's active subscriptions."""

import json
from datetime import datetime
import logging
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload

from app.github import routes as github
from app.models import FindingSeverity, PullRequest, Repository, Review, ReviewStatus
from app.reviews.recovery import STAGES, utc
from app.reviews.references import code_link
from app.reviews.results import ERRORS, FINDING_SCHEMA_VERSION, PromptVersion, ReviewProvenance
from app.reviews.retry import stage_retry
from app.reviews.tasks import publish_review
from app.security.screening import ScreeningError, screen_model
from app.validation.contracts import FindingAssessment, SnapshotIdentity, ValidationExecution, ValidationReport
from app.validation.service import assess, evidence_integrity

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/reviews", tags=["reviews"])


class FindingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    category: str
    severity: FindingSeverity
    file_path: str | None
    start_line: int | None
    end_line: int | None
    title: str
    explanation: str
    recommended_action: str
    confidence: float | None
    evidence: str | None
    impact: str | None
    code_url: str | None = None
    validation: FindingAssessment | None = None


class ValidationResponse(ValidationExecution):
    enabled: bool
    attempted: bool
    incomplete_coverage: bool
    correlation_ms: int


class StageResponse(BaseModel):
    stage: str
    status: Literal["running", "completed", "retry_scheduled", "failed", "unavailable", "skipped"]
    retry_count: int = 0
    error_code: str | None = None
    failure_category: Literal["transient", "permanent", "ambiguous", "unknown"] | None = None


class RecoveryResponse(BaseModel):
    current_stage: str | None
    next_retry_at: datetime | None
    stages: list[StageResponse]
    unavailable_sections: list[Literal["validation"]]
    disposition: Literal["closed", "manual_retry_requires_live_authorization", "manual_retry_admitted"] | None
    recovery_review_id: UUID | None = None


def recovery_response(review):
    data = review.recovery or {}
    if not data:
        return None
    dead = data.get("dead_letter", {})
    current = data.get("stage")
    return RecoveryResponse(
        current_stage=current if current in STAGES else None, next_retry_at=utc(review.retry_at) if review.retry_at else None,
        stages=[StageResponse(stage=name, status=details["status"], retry_count=details.get("retry_count", 0),
                              error_code=details.get("code") if details.get("code") in ERRORS else None,
                              failure_category=details.get("category"))
                for name, details in data.get("stages", {}).items() if name in STAGES],
        unavailable_sections=["validation"] if review.status == ReviewStatus.PARTIAL else [],
        disposition=dead.get("disposition"), recovery_review_id=dead.get("recovery_review_id"),
    )


class InboxReviewResponse(BaseModel):
    id: UUID
    repository: str
    pull_request_number: int
    title: str
    status: ReviewStatus
    commit_sha: str
    retry_of_review_id: UUID | None
    trigger_source: Literal["manual_retry", "webhook", "reconciliation", "legacy"]
    analysis_verified: bool
    prompt_version: PromptVersion | None
    finding_schema_version: Literal[1, 2] | None
    review_mode: Literal["diff-only", "repository-aware"] | None
    summary: str | None
    findings: list[FindingResponse]
    error_message: str | None
    validation: ValidationResponse | None = None
    recovery: RecoveryResponse | None = None


class ReviewsResponse(BaseModel):
    reviews: list[InboxReviewResponse]


SEVERITY_PRIORITY = {severity: rank for rank, severity in enumerate(FindingSeverity)}


def verified_provenance(review: Review) -> ReviewProvenance | None:
    if review.status not in {ReviewStatus.COMPLETED, ReviewStatus.PARTIAL} or not review.summary or not review.summary.strip():
        return None
    try:
        provenance = ReviewProvenance.model_validate_json(json.dumps(review.analysis_provenance))
        if provenance.commit_sha == review.commit_sha and provenance.finding_count == len(review.findings):
            return provenance
    except (ValidationError, ValueError, TypeError):
        pass
    return None


def safe_validation_report(review, provenance, github_id) -> ValidationReport | None:
    if provenance is None or review.validation_report is None:
        return None
    try:
        report = ValidationReport.model_validate_json(json.dumps(review.validation_report))
        if (report.snapshot != SnapshotIdentity(
                review_id=review.id, repository_id=github_id, commit_sha=review.commit_sha,
                base_sha=provenance.base_sha)
                or not evidence_integrity(report)
                or report.assessments != {finding.id: assess(report, finding) for finding in review.findings}
                or screen_model(report) != report):
            return None
        return report
    except (ValueError, TypeError, ScreeningError):
        return None


@router.get("", response_model=ReviewsResponse)
def get_reviews(user: github.CurrentUser, db: github.Database, response: Response,
                limit: Annotated[int, Query(ge=1, le=100)] = 100):
    response.headers["Cache-Control"] = "no-store"
    authorized = {repo.id: grant.full_name for repo, grant in github.verified_repository_grants(db, user)}
    rows = db.execute(select(Review, PullRequest, Repository.github_repository_id).join(
        PullRequest, Review.pull_request_id == PullRequest.id,
    ).join(Repository, Repository.id == PullRequest.repository_id).where(
        PullRequest.repository_id.in_(authorized),
    ).options(selectinload(Review.findings)).order_by(Review.created_at.desc(), Review.id.desc()).limit(limit))
    responses = []
    for review, pr, github_id in rows:
        repository = authorized[pr.repository_id]
        provenance = verified_provenance(review)
        schema_version = (provenance.finding_schema_version or 1) if provenance else None
        try:
            findings = sorted(review.findings, key=lambda f: (
                SEVERITY_PRIORITY[f.severity], f.file_path or "", f.start_line or 0, str(f.id),
            )) if provenance else []
            item = InboxReviewResponse(
                id=review.id, repository=repository, pull_request_number=pr.number,
                title=pr.title or f"Pull request #{pr.number}", status=review.status,
                commit_sha=review.commit_sha, analysis_verified=provenance is not None,
                prompt_version=provenance.prompt_version if provenance else None,
                finding_schema_version=schema_version, review_mode=provenance.review_mode if provenance else None,
                retry_of_review_id=review.retry_of_review_id,
                trigger_source=("manual_retry" if review.retry_of_review_id else
                                "reconciliation" if review.reconciliation_source else
                                "webhook" if review.github_delivery_id else "legacy"),
                summary=review.summary if provenance else None,
                findings=[FindingResponse.model_validate(f) for f in findings],
                # Never return arbitrary legacy/internal exception strings.
                error_message=ERRORS.get(review.error_code, ERRORS["processing"]) if review.status == ReviewStatus.FAILED else None,
            )
            # Read-time protection also covers historical text and PR metadata.
            safe = screen_model(item)
            safe.recovery = recovery_response(review)
            if (schema_version == FINDING_SCHEMA_VERSION and safe.repository == repository
                    and safe.commit_sha == review.commit_sha):
                for original, finding in zip(item.findings, safe.findings, strict=True):
                    if finding.file_path == original.file_path:
                        finding.code_url = code_link(safe.repository, safe.commit_sha, finding.file_path,
                                                     finding.start_line, finding.end_line)
            report = safe_validation_report(review, provenance, github_id)
            if report is not None:
                # Attach only after screening the AI report. Validate each payload
                # separately so optional tool evidence cannot exhaust its budget.
                safe.validation = ValidationResponse(
                    **report.model_dump(exclude={"assessments"}),
                    enabled=report.status != "disabled", attempted=bool(report.runs),
                    # v1 scans only changed Python files and two rules.
                    incomplete_coverage=True,
                )
                for original, finding in zip(item.findings, safe.findings, strict=True):
                    if finding.file_path == original.file_path and finding.title == original.title:
                        finding.validation = report.assessments[finding.id]
            responses.append(safe)
        except Exception:
            raise HTTPException(status_code=503, detail="Review content is unavailable for safe display.") from None
    db.commit()
    return ReviewsResponse(reviews=responses)


class RetryResponse(BaseModel):
    review_id: UUID
    retry_of_review_id: UUID
    status: ReviewStatus
    trigger_source: Literal["manual_retry"] = "manual_retry"


@router.post("/{review_id}/retry", status_code=202, response_model=RetryResponse,
             responses={200: {"model": RetryResponse, "description": "Existing retry attempt"}})
def retry_review(review_id: UUID, user: github.CurrentUser, db: github.Database, response: Response):
    response.headers["Cache-Control"] = "no-store"
    try:
        try:
            review, created = stage_retry(db, user.id, review_id, github.get_github_service)
        except HTTPException:
            db.commit()  # Preserve any GitHub credential rotation on controlled rejection.
            raise
        result = RetryResponse(review_id=review.id, retry_of_review_id=review_id, status=review.status)
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        logger.warning("Manual review admission storage unavailable")
        raise HTTPException(503, "Review admission is temporarily unavailable.") from None
    if result.status == ReviewStatus.QUEUED:
        try:
            publish_review(db, result.review_id)
        except (RuntimeError, SQLAlchemyError):
            db.rollback()
            logger.warning("Manual review dispatch deferred review_id=%s", result.review_id)
            raise HTTPException(
                503, "The retry was saved, but the queue is temporarily unavailable. "
                     "It will be dispatched when the queue recovers.",
            ) from None
    if not created:
        response.status_code = 200
    return result
