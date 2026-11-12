"""Stage durable review rows before publishing to Celery after commit."""

from sqlalchemy.orm import Session

from app.models import PullRequest, Review, ReviewStatus


def queue_review(db: Session, pull_request: PullRequest, commit_sha: str,
                 delivery_id: str, *, base=None, version_id=None) -> Review:
    """Stage a queued review in the caller's transaction, without processing it.

    Webhook dispatch consumes committed rows, so workers cannot race an
    uncommitted review. This function never publishes tasks itself.
    """
    review = Review(pull_request_id=pull_request.id, commit_sha=commit_sha,
                    github_delivery_id=delivery_id, pinned_base_sha=base, version_id=version_id, status=ReviewStatus.QUEUED)
    db.add(review)
    db.flush()
    return review
