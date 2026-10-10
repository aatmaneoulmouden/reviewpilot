"""Read-only inbox scoped to the authenticated user's active subscriptions."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user
from app.database import get_db
from app.models import MonitoredRepository, PullRequest, Repository, Review, ReviewStatus, User

router = APIRouter(prefix="/api/reviews", tags=["reviews"])


class InboxReviewResponse(BaseModel):
    id: UUID
    repository: str
    pull_request_number: int
    title: str
    status: ReviewStatus


class ReviewsResponse(BaseModel):
    reviews: list[InboxReviewResponse]


@router.get("", response_model=ReviewsResponse)
def get_reviews(user: Annotated[User, Depends(get_current_user)],
                db: Annotated[Session, Depends(get_db)],
                limit: Annotated[int, Query(ge=1, le=100)] = 100):
    rows = db.execute(select(Review, PullRequest, Repository).join(
        PullRequest, Review.pull_request_id == PullRequest.id,
    ).join(Repository, PullRequest.repository_id == Repository.id).join(
        MonitoredRepository, MonitoredRepository.repository_id == Repository.id,
    ).where(
        MonitoredRepository.user_id == user.id,
        MonitoredRepository.is_active.is_(True),
    ).order_by(Review.created_at.desc(), Review.id.desc()).limit(limit))
    return ReviewsResponse(reviews=[InboxReviewResponse(
        id=review.id, repository=repository.full_name, pull_request_number=pr.number,
        title=pr.title or f"Pull request #{pr.number}", status=review.status,
    ) for review, pr, repository in rows])
