"""Persisted review reports scoped to the user's active subscriptions."""

import json
import logging
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload

from app.github import routes as github
from app.models import PullRequest, Repository, Review, ReviewStatus
from app.reviews.results import ERRORS, ReviewProvenance, FindingResult
from app.reviews.retry import stage_retry
from app.reviews.tasks import publish_review
from app.security.screening import screen_model

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/reviews", tags=["reviews"])


class FindingResponse(FindingResult):
    model_config = ConfigDict(from_attributes=True)
    id: UUID


class InboxReviewResponse(BaseModel):
    id: UUID
    repository: str
    pull_request_number: int
    title: str
    status: ReviewStatus
    commit_sha: str
    retry_of_review_id: UUID | None
    trigger_source: Literal["manual_retry", "webhook", "legacy"]
    analysis_verified: bool
    summary: str | None
    findings: list[FindingResponse]
    error_message: str | None


class ReviewsResponse(BaseModel):
    reviews: list[InboxReviewResponse]


def has_verified_analysis(review: Review) -> bool:
    if review.status != ReviewStatus.COMPLETED or not review.summary or not review.summary.strip():
        return False
    try:
        provenance = ReviewProvenance.model_validate_json(json.dumps(review.analysis_provenance))
        return provenance.commit_sha == review.commit_sha and provenance.finding_count == len(review.findings)
    except (ValidationError, ValueError, TypeError):
        return False


@router.get("", response_model=ReviewsResponse)
def get_reviews(user: github.CurrentUser, db: github.Database, response: Response,
                limit: Annotated[int, Query(ge=1, le=100)] = 100):
    response.headers["Cache-Control"] = "no-store"
    authorized = github.verified_selection(db, user)
    rows = db.execute(select(Review, PullRequest, Repository).join(
        PullRequest, Review.pull_request_id == PullRequest.id,
    ).join(Repository, PullRequest.repository_id == Repository.id).where(
        Repository.id.in_([repo.id for repo in authorized]),
    ).options(selectinload(Review.findings)).order_by(Review.created_at.desc(), Review.id.desc()).limit(limit))
    responses = []
    for review, pr, repository in rows:
        verified = has_verified_analysis(review)
        try:
            item = InboxReviewResponse(
                id=review.id, repository=repository.full_name, pull_request_number=pr.number,
                title=pr.title or f"Pull request #{pr.number}", status=review.status,
                commit_sha=review.commit_sha, analysis_verified=verified,
                retry_of_review_id=review.retry_of_review_id,
                trigger_source=("manual_retry" if review.retry_of_review_id else
                                "webhook" if review.github_delivery_id else "legacy"),
                summary=review.summary if verified else None,
                findings=[FindingResponse.model_validate(f) for f in sorted(review.findings, key=lambda f: (f.file_path or "", f.start_line or 0, str(f.id)))] if verified else [],
                # Never return arbitrary legacy/internal exception strings.
                error_message=ERRORS.get(review.error_code, ERRORS["processing"]) if review.status == ReviewStatus.FAILED else None,
            )
            # Read-time protection also covers historical text and PR metadata.
            responses.append(screen_model(item))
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
