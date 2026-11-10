"""Persisted review reports scoped to the user's active subscriptions."""

import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.github import routes as github
from app.models import PullRequest, Repository, Review, ReviewStatus
from app.reviews.results import ERRORS, ReviewProvenance, FindingResult
from app.security.screening import screen_model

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
