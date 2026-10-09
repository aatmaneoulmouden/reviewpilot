"""Worker-only boundary for future pull request review processing."""

from sqlalchemy.orm import Session

from app.models import Review


def process_pull_request_review(db: Session, review: Review) -> None:
    """Placeholder: successful execution currently creates no review findings.

    Future PR retrieval, AI review, RAG, and validation belong here. Use the
    review's commit_sha snapshot rather than the PR's mutable head_sha.
    The task owns the transaction; implementations must not commit here.
    """
