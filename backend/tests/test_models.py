"""Model behavior and database constraints without touching the configured Neon DB."""

import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import Base
from app.models import (
    EmailNotification, FindingSeverity, GitHubConnection, MonitoredRepository,
    NotificationStatus, PullRequest, Repository, RepositoryChunk, Review,
    ReviewFinding, ReviewStatus, User, ValidationKind, ValidationResult,
)


@pytest.fixture
def session():
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def make_pr(session):
    repository = Repository(github_repository_id=123, owner_login="owner", name="repo",
                            full_name="owner/repo", github_url="https://github.com/owner/repo")
    pr = PullRequest(repository=repository, number=1, base_branch="main", head_branch="feature",
                     head_sha="a" * 40, github_url="https://github.com/owner/repo/pull/1")
    session.add(pr)
    session.flush()
    return pr


def make_finding(review, **overrides):
    values = dict(review=review, category="Security", severity=FindingSeverity.HIGH,
                  file_path="app.py", start_line=1, end_line=2, title="Unsafe input",
                  explanation="Input is unchecked", recommended_action="Validate input",
                  confidence=0.9, supporting_evidence={"snippet": "input()"})
    values.update(overrides)
    return ReviewFinding(**values)


def test_full_model_graph_and_independent_notification_status(session):
    pr = make_pr(session)
    user = User(email="member@example.com")
    connection = GitHubConnection(user=user, github_user_id=456, github_login="member", installation_id=789)
    monitored = MonitoredRepository(user=user, repository=pr.repository, github_connection=connection)
    review = Review(pull_request=pr, commit_sha=pr.head_sha, status=ReviewStatus.COMPLETED)
    finding = make_finding(review)
    validation = ValidationResult(review=review, finding=finding, kind=ValidationKind.SECURITY)
    notification = EmailNotification(review=review, user=user, recipient_email=user.email,
                                     status=NotificationStatus.FAILED, error_message="Delivery failed")
    chunk = RepositoryChunk(repository=pr.repository, commit_sha=pr.head_sha, file_path="app.py",
                            chunk_index=0, start_line=1, end_line=2, language="python",
                            chunk_text="input()", embedding=[0.1, 0.2])
    session.add_all([monitored, validation, notification, chunk])
    session.commit()
    session.expire_all()

    assert user.github_connections == [connection]
    assert user.monitored_repositories == [monitored]
    assert pr.repository.chunks == [chunk]
    assert pr.reviews == [review]
    assert review.findings == [finding]
    assert review.validation_results == [validation]
    assert finding.validation_results == [validation]
    assert validation.finding is finding
    assert review.email_notifications == [notification]
    assert review.status == ReviewStatus.COMPLETED
    assert notification.status == NotificationStatus.FAILED
    assert finding.supporting_evidence == {"snippet": "input()"}
    assert chunk.embedding == [0.1, 0.2]
    assert review.created_at is not None and review.updated_at is not None
    assert connection.credential_reference is None


def test_review_preserves_commit_and_allows_reruns(session):
    pr = make_pr(session)
    original_sha = pr.head_sha
    review = Review(pull_request=pr, commit_sha=original_sha)
    rerun = Review(pull_request=pr, commit_sha=original_sha)
    session.add_all([review, rerun])
    session.commit()
    pr.head_sha = "b" * 40
    session.commit()
    session.expire_all()
    assert review.commit_sha == original_sha == rerun.commit_sha
    assert review.status == ReviewStatus.QUEUED
    assert pr.head_sha != review.commit_sha


def test_validation_can_be_review_wide_but_cannot_reference_another_reviews_finding(session):
    pr = make_pr(session)
    review = Review(pull_request=pr, commit_sha=pr.head_sha)
    other_review = Review(pull_request=pr, commit_sha=pr.head_sha)
    finding = make_finding(review)
    session.add_all([finding, other_review])
    session.flush()
    session.add(ValidationResult(review=review, kind=ValidationKind.TEST))
    session.commit()
    session.add(ValidationResult(review=other_review, finding=finding, kind=ValidationKind.LINT))
    with pytest.raises(IntegrityError):
        session.flush()


@pytest.mark.parametrize("overrides", [
    {"confidence": -0.1}, {"confidence": 1.1},
    {"start_line": 0}, {"start_line": 3, "end_line": 2},
    {"start_line": None, "end_line": 2},
])
def test_finding_rejects_invalid_confidence_and_ranges(session, overrides):
    pr = make_pr(session)
    review = Review(pull_request=pr, commit_sha=pr.head_sha)
    session.add(make_finding(review, **overrides))
    with pytest.raises(IntegrityError):
        session.flush()


def test_duplicate_pr_and_monitoring_are_rejected(session):
    pr = make_pr(session)
    user = User(email="member@example.com")
    session.add(MonitoredRepository(user=user, repository=pr.repository))
    session.commit()
    with pytest.raises(IntegrityError), session.begin_nested():
        session.add(MonitoredRepository(user=user, repository=pr.repository))
        session.flush()
    with pytest.raises(IntegrityError), session.begin_nested():
        session.add(PullRequest(repository=pr.repository, number=1, base_branch="main",
                                head_branch="other", head_sha="b" * 40, github_url=pr.github_url))
        session.flush()


@pytest.mark.parametrize("commit_sha", [None, "short"])
def test_review_requires_full_commit_sha(session, commit_sha):
    pr = make_pr(session)
    session.add(Review(pull_request=pr, commit_sha=commit_sha))
    with pytest.raises(IntegrityError):
        session.flush()


def test_database_rejects_severity_as_processing_status(session):
    pr = make_pr(session)
    # Raw SQL bypasses Python enum validation and exercises the DB check constraint.
    with pytest.raises(IntegrityError):
        session.execute(text("INSERT INTO reviews (id, pull_request_id, commit_sha, status) "
                             "VALUES (:id, :pr, :sha, 'High')"),
                        {"id": uuid4().hex, "pr": pr.id.hex, "sha": pr.head_sha})


def test_orphan_foreign_keys_are_rejected(session):
    session.add(Review(pull_request_id=uuid4(), commit_sha="a" * 40))
    with pytest.raises(IntegrityError):
        session.flush()


def test_migration_generates_all_tables_and_reverse_sql():
    backend = Path(__file__).resolve().parents[1]
    env = dict(os.environ, DATABASE_URL="postgresql://user:private-password@localhost/test")
    command = [sys.executable, "-m", "alembic", "-c", str(backend / "alembic.ini")]
    upgrade = subprocess.run(command + ["upgrade", "head", "--sql"], cwd=backend, env=env,
                             capture_output=True, text=True, check=True).stdout
    downgrade = subprocess.run(command + ["downgrade", "0013:0001", "--sql"], cwd=backend,
                               env=env, capture_output=True, text=True, check=True).stdout
    assert len(Base.metadata.tables) == 21
    for table in Base.metadata.tables:
        assert f"CREATE TABLE {table} (" in upgrade
        if table not in {"retention_policies", "security_audit_events"}:
            assert f"DROP TABLE {table};" in downgrade
    assert "BEFORE UPDATE OR DELETE OR TRUNCATE" in upgrade
    assert "ADD COLUMN encrypted_user_credentials TEXT" in upgrade
    assert "DROP COLUMN encrypted_user_credentials" in downgrade
    assert "ADD COLUMN analysis_provenance JSONB" in upgrade
    assert "DROP COLUMN analysis_provenance" in downgrade
    assert "ADD COLUMN error_code" in upgrade
    assert "JSONB" in upgrade
    assert "fk_validation_finding_same_review" in upgrade
    assert "uq_review_webhook_pr_commit" in upgrade
    assert "WHERE github_delivery_id IS NOT NULL" in upgrade
    assert "DROP COLUMN github_delivery_id" in downgrade
    assert "uq_review_retry_parent" in upgrade
    assert "ck_review_retry_metadata" in upgrade
    assert "DROP COLUMN retry_of_review_id" in downgrade
    assert "ADD COLUMN validation_report JSONB" in upgrade
    assert "DROP COLUMN validation_report" in downgrade
    for field in ("evidence", "impact"):
        assert f"ALTER TABLE review_findings ADD COLUMN {field} TEXT;" in upgrade
        assert f"ALTER TABLE review_findings DROP COLUMN {field};" in downgrade
    assert "ADD COLUMN recovery JSONB" in upgrade
    assert "ADD COLUMN retry_at TIMESTAMP WITH TIME ZONE" in upgrade
    assert "DROP COLUMN recovery" in downgrade
    assert "'Partial'" in upgrade
    assert "'Partial'" not in downgrade
    assert "private-password" not in upgrade + downgrade
