"""Exercise real task transactions with SQLite; no Redis or PostgreSQL server."""

from uuid import uuid4
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import PullRequest, Repository, Review, ReviewFinding, ReviewStatus
from app.reviews.results import ProcessingOutcome, ReviewOutputV2, ReviewProvenance, ERRORS
from app.reviews import tasks


def valid_outcome(findings=None):
    output = ReviewOutputV2.model_validate_json(__import__("json").dumps({
        "commit_sha": "a" * 40, "summary": "Reviewed the supplied diff.", "findings": findings or []}))
    return ProcessingOutcome(output=output, provenance=ReviewProvenance(
        version=1, provider="openai", model="configured-model", response_id="resp_test",
        commit_sha="a" * 40, base_sha="b" * 40, context_sha256="c" * 64,
        file_count=1, finding_count=len(output.findings),
        prompt_version="review-diff-v2", finding_schema_version=2))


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
    processor = Mock(return_value=valid_outcome())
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
        return valid_outcome()

    processor.side_effect = process
    tasks.review_pull_request.run(str(identity))
    processor.assert_called_once()
    with sessions() as db:
        review = db.get(Review, identity)
        assert review.status == ReviewStatus.COMPLETED
        assert review.completed_at >= review.started_at
        assert review.error_message is None
        assert review.summary == "Reviewed the supplied diff."
        assert review.analysis_provenance["commit_sha"] == review.commit_sha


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
    def process(db, review):
        tasks.review_pull_request.run(str(identity))
        return valid_outcome()
    processor.side_effect = process
    tasks.review_pull_request.run(str(identity))
    processor.assert_called_once()


@pytest.mark.parametrize("identity", ["invalid", "", None])
def test_invalid_id_is_safe_noop(context, identity):
    tasks.review_pull_request.run(identity)
    context[2].assert_not_called()


@pytest.mark.parametrize("placeholder", [None, {}, True, Mock()])
def test_placeholder_cannot_complete(context, placeholder):
    sessions, identity, processor = context
    processor.return_value = placeholder
    with pytest.raises(RuntimeError, match="invalid"):
        tasks.review_pull_request.run(str(identity))
    with sessions() as db:
        review = db.get(Review, identity)
        assert review.status == ReviewStatus.FAILED
        assert review.summary is None and review.analysis_provenance is None


def test_wrong_commit_outcome_cannot_complete(context):
    sessions, identity, processor = context
    with sessions() as db:
        db.get(Review, identity).commit_sha = "d" * 40
        db.commit()
    with pytest.raises(RuntimeError, match="invalid"):
        tasks.review_pull_request.run(str(identity))
    with sessions() as db:
        assert db.get(Review, identity).status == ReviewStatus.FAILED


@pytest.mark.parametrize("failure_point", ["flush", "commit"])
def test_persistence_failure_rolls_back_all_results(context, monkeypatch, failure_point):
    sessions, identity, processor = context
    processor.return_value = valid_outcome([{
        "category": "Correctness", "severity": "High", "file_path": "app.py",
        "start_line": 1, "end_line": 1, "title": "Bug", "explanation": "Unchecked value",
        "recommended_action": "Validate it", "confidence": 0.9,
        "evidence": "The input reaches the operation unchecked.", "impact": "Invalid input can stop it."}])
    session = sessions()
    monkeypatch.setattr(tasks, "SessionLocal", lambda: session)
    original_commit = session.commit
    original_flush = session.flush
    commits = 0
    failed = False

    def commit():
        nonlocal commits
        commits += 1
        if failure_point == "commit" and commits == 2:
            raise RuntimeError("private SQL payload")
        original_commit()

    def flush(*args, **kwargs):
        nonlocal failed
        original_flush(*args, **kwargs)
        if failure_point == "flush" and not session.new and not failed and any(isinstance(row, Review) and row.analysis_provenance for row in session.identity_map.values()):
            failed = True
            # Writes have reached the database transaction, but are uncommitted.
            raise RuntimeError("private SQL payload")

    monkeypatch.setattr(session, "commit", commit)
    if failure_point == "flush":
        monkeypatch.setattr(session, "flush", flush)
    with pytest.raises(RuntimeError, match="could not be saved"):
        tasks.review_pull_request.run(str(identity))
    with sessions() as db:
        review = db.get(Review, identity)
        assert review.status == ReviewStatus.FAILED and review.error_code == "persistence"
        assert review.summary is None and review.analysis_provenance is None
        assert db.query(ReviewFinding).count() == 0


def test_processor_cannot_mutate_commit_snapshot(context):
    sessions, identity, processor = context

    def process(db, review):
        review.commit_sha = 'd' * 40
        return valid_outcome()

    processor.side_effect = process
    with pytest.raises(RuntimeError, match='invalid'):
        tasks.review_pull_request.run(str(identity))
    with sessions() as db:
        review = db.get(Review, identity)
        assert review.commit_sha == 'a' * 40 and review.status == ReviewStatus.FAILED


def test_database_failure_does_not_expose_connection_details(context, monkeypatch):
    _, identity, _ = context
    monkeypatch.setattr(tasks, 'SessionLocal', Mock(side_effect=ValueError('postgres://private:secret@host')))
    with pytest.raises(RuntimeError) as error:
        tasks.review_pull_request.run(str(identity))
    assert str(error.value) == ERRORS['persistence']


@pytest.mark.parametrize("event_type", ["completed", "failed", "retry", "abandoned"])
def test_notification_intent_follows_committed_review_lifecycle(context, monkeypatch, event_type):
    from datetime import timedelta
    from sqlalchemy import select
    from app.models import MonitoredRepository, NotificationPreference, ReviewEmail, User
    from app.notifications import tasks as email_tasks
    from app.reviews.recovery import TransientReviewError

    sessions, identity, processor = context
    publish = Mock(side_effect=ConnectionError("broker unavailable"))
    monkeypatch.setattr(email_tasks.dispatch_email, "apply_async", publish)
    with sessions() as db:
        row = db.get(Review, identity)
        user = User(email="opted-in@example.test")
        db.add(user)
        db.flush()
        db.add_all([NotificationPreference(user_id=user.id, enabled=True, revision=1),
                    MonitoredRepository(user_id=user.id, repository_id=row.pull_request.repository_id)])
        if event_type == "abandoned":
            row.status = ReviewStatus.RUNNING
            row.started_at = tasks.clock(db) - timedelta(minutes=20)
        db.commit()
    if event_type == "failed":
        processor.side_effect = ValueError()
        with pytest.raises(RuntimeError):
            tasks.review_pull_request.run(str(identity))
    elif event_type == "abandoned":
        tasks.recover_reviews.run()
    else:
        if event_type == "retry":
            processor.side_effect = [TransientReviewError("authorization"), valid_outcome()]
            tasks.review_pull_request.run(str(identity))
            with sessions() as db:
                row = db.get(Review, identity)
                assert row.status == ReviewStatus.QUEUED and not db.scalar(select(ReviewEmail))
                row.retry_at = tasks.clock(db) - timedelta(seconds=1)
                db.commit()
        tasks.review_pull_request.run(str(identity))
    tasks.review_pull_request.run(str(identity))
    with sessions() as db:
        row = db.get(Review, identity)
        intent = db.scalars(select(ReviewEmail)).one()
        expected = "failed" if event_type in {"failed", "abandoned"} else "completed"
        assert row.status.value.lower() == intent.event == expected
        assert intent.provider == "off"
    assert processor.call_count == {"completed": 1, "retry": 2, "failed": 1, "abandoned": 0}[event_type]
    publish.assert_called_once()
