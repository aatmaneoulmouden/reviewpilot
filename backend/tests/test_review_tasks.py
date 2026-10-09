"""Exercise real task transactions with SQLite; no Redis or PostgreSQL server."""

from uuid import uuid4
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import PullRequest, Repository, Review, ReviewStatus
from app.reviews import tasks


@pytest.fixture
def context(monkeypatch, tmp_path):
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    engine = create_engine(f"sqlite:///{tmp_path / 'tasks.db'}")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(tasks, "SessionLocal", sessions)
    processor = Mock()
    monkeypatch.setattr(tasks, "process_pull_request_review", processor)
    with sessions() as db:
        repo = Repository(github_repository_id=10, owner_login="owner", name="project",
                          full_name="owner/project", github_url="https://github.com/owner/project")
        pr = PullRequest(repository=repo, number=1, base_branch="main", head_branch="feature",
                         head_sha="a" * 40, github_url="https://github.com/owner/project/pull/1")
        review = Review(pull_request=pr, commit_sha="a" * 40)
        db.add(review)
        db.commit()
        identity = review.id
    yield sessions, identity, processor
    engine.dispose()


def test_valid_task_queued_running_completed(context):
    sessions, identity, processor = context

    def process(db, review):
        assert review.id == identity and review.status == ReviewStatus.RUNNING
        assert review.started_at is not None and review.completed_at is None
        # Running must be committed and visible to a separate worker/session.
        with sessions() as other:
            assert other.get(Review, identity).status == ReviewStatus.RUNNING
        review.summary = "Placeholder processed"

    processor.side_effect = process
    tasks.review_pull_request.run(str(identity))
    processor.assert_called_once()
    with sessions() as db:
        review = db.get(Review, identity)
        assert review.status == ReviewStatus.COMPLETED
        assert review.completed_at >= review.started_at
        assert review.error_message is None
        assert review.summary == "Placeholder processed"


def test_failed_transition_sanitizes_error_and_rolls_back_processing(context):
    sessions, identity, processor = context

    def fail(db, review):
        review.summary = "Partial write"
        db.flush()
        raise ValueError("Bearer secret-token redis://user:password@host")

    processor.side_effect = fail
    with pytest.raises(RuntimeError, match=tasks.SAFE_REVIEW_ERROR) as error:
        tasks.review_pull_request.run(str(identity))
    assert "secret-token" not in str(error.value)
    assert error.value.__suppress_context__
    with sessions() as db:
        review = db.get(Review, identity)
        assert review.status == ReviewStatus.FAILED
        assert review.started_at is not None and review.completed_at is not None
        assert review.error_message == tasks.SAFE_REVIEW_ERROR
        assert review.summary is None


def test_missing_review(context):
    _, _, processor = context
    assert tasks.review_pull_request.run(str(uuid4())) is None
    processor.assert_not_called()


@pytest.mark.parametrize("status", [ReviewStatus.COMPLETED, ReviewStatus.RUNNING, ReviewStatus.FAILED])
def test_nonqueued_review_is_unchanged(context, status):
    sessions, identity, processor = context
    with sessions() as db:
        review = db.get(Review, identity)
        review.status = status
        review.summary = "Existing summary"
        review.error_message = "Existing error"
        db.commit()
    tasks.review_pull_request.run(str(identity))
    processor.assert_not_called()
    with sessions() as db:
        review = db.get(Review, identity)
        assert review.status == status
        assert review.summary == "Existing summary" and review.error_message == "Existing error"
        assert review.started_at is None and review.completed_at is None


def test_duplicate_execution_after_completion(context):
    sessions, identity, processor = context
    tasks.review_pull_request.run(str(identity))
    with sessions() as db:
        completed_at = db.get(Review, identity).completed_at
    tasks.review_pull_request.run(str(identity))
    processor.assert_called_once()
    with sessions() as db:
        assert db.get(Review, identity).completed_at == completed_at


def test_duplicate_execution_while_running(context):
    _, identity, processor = context
    processor.side_effect = lambda db, review: tasks.review_pull_request.run(str(identity))
    tasks.review_pull_request.run(str(identity))
    processor.assert_called_once()


@pytest.mark.parametrize("identity", ["invalid", "", None])
def test_invalid_id_is_safe_noop(context, identity):
    tasks.review_pull_request.run(identity)
    context[2].assert_not_called()
