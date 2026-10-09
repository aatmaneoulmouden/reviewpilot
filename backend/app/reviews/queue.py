"""Durable queue boundary; a future worker can consume committed Queued rows."""

from sqlalchemy.orm import Session

from app.models import PullRequest, Review, ReviewStatus


def queue_review(db: Session, pull_request: PullRequest, commit_sha: str,
                 delivery_id: str) -> Review:
    """Stage a queued review in the caller's transaction, without processing it.

    A future Celery dispatcher should consume committed rows (or an outbox),
    rather than publishing tasks before this transaction commits.
    """
    review = Review(pull_request_id=pull_request.id, commit_sha=commit_sha,
                    github_delivery_id=delivery_id, status=ReviewStatus.QUEUED)
    db.add(review)
    db.flush()
    return review
