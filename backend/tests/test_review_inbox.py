"""Inbox authentication, subscription isolation, ordering, and status payloads."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models import MonitoredRepository, PullRequest, Repository, Review, ReviewStatus
from app.reviews.routes import router
from test_github import HEADERS, connect, context as github_context, settings
from test_monitored_repositories import context as monitored_context, put


@pytest.fixture
def context(monitored_context):
    monitored_context[0].app.include_router(router)
    return monitored_context


def test_empty_and_authentication(context):
    client = context[0]
    assert client.get('/api/reviews').status_code == 401
    assert client.get('/api/reviews', headers={'Authorization': 'Bearer invalid'}).status_code == 401
    assert client.get('/api/reviews', headers=HEADERS).json() == {'reviews': []}


def seed(context):
    connect(context)
    assert put(context, [10]).status_code == 200
    db = context[1]
    repo = db.scalar(select(Repository))
    pr = PullRequest(repository_id=repo.id, number=1, title='Improve checks',
                     base_branch='main', head_branch='feature', head_sha='a' * 40,
                     github_url='https://github.com/octocat/project/pull/1')
    db.add(pr)
    db.flush()
    now = datetime.now(timezone.utc)
    for index, status in enumerate(ReviewStatus):
        db.add(Review(pull_request_id=pr.id, commit_sha='a' * 40, status=status,
                      created_at=now + timedelta(seconds=index), error_message='internal-only'))
    db.commit()


def test_statuses_order_and_limit(context):
    seed(context)
    client = context[0]
    response = client.get('/api/reviews', headers=HEADERS)
    assert response.status_code == 200
    reviews = response.json()['reviews']
    assert [review['status'] for review in reviews] == ['Failed', 'Completed', 'Running', 'Queued', 'Partial']
    assert reviews[0]['repository'] == 'octocat/project'
    assert reviews[0]['pull_request_number'] == 1
    assert reviews[0]['title'] == 'Improve checks'
    assert 'internal-only' not in response.text
    assert len(client.get('/api/reviews?limit=2', headers=HEADERS).json()['reviews']) == 2
    for limit in [0, 101]:
        assert client.get(f'/api/reviews?limit={limit}', headers=HEADERS).status_code == 422


def test_other_users_and_inactive_subscriptions_cannot_see_reviews(context):
    seed(context)
    client, db, _, _, provider, *_ = context
    provider.subject = 'other-user'
    assert client.get('/api/reviews', headers=HEADERS).json() == {'reviews': []}
    provider.subject = 'local-1'
    db.scalar(select(MonitoredRepository)).is_active = False
    db.commit()
    assert client.get('/api/reviews', headers=HEADERS).json() == {'reviews': []}


def test_application_registers_inbox():
    from app.main import app
    assert 'get' in app.openapi()['paths']['/api/reviews']


def test_persisted_reports_and_zero_findings_are_user_scoped(context):
    from app.models import ReviewFinding, FindingSeverity
    from test_review_tasks import valid_outcome
    seed(context)
    client, db, _, _, provider, *_ = context
    completed = db.scalar(select(Review).where(Review.status == ReviewStatus.COMPLETED))
    outcome = valid_outcome()
    completed.summary = outcome.output.summary
    completed.analysis_provenance = outcome.provenance.model_dump(
        mode='json', exclude={'prompt_version', 'finding_schema_version'},
    )
    db.commit()
    report = next(r for r in client.get('/api/reviews', headers=HEADERS).json()['reviews'] if r['status'] == 'Completed')
    assert report['analysis_verified'] is True and report['findings'] == []
    assert report['summary'] == outcome.output.summary and report['commit_sha'] == 'a' * 40
    completed.analysis_provenance = dict(completed.analysis_provenance, finding_count=1)
    db.add(ReviewFinding(review=completed, category='Old free-text category', severity=FindingSeverity.HIGH,
                         title='Bug', explanation='A concrete issue', recommended_action='Validate input'))
    db.commit()
    report = next(r for r in client.get('/api/reviews', headers=HEADERS).json()['reviews'] if r['status'] == 'Completed')
    assert report['analysis_verified'] is True
    assert report['findings'][0]['title'] == 'Bug'
    assert report['finding_schema_version'] == 1 and report['prompt_version'] is None
    finding = report['findings'][0]
    assert finding['category'] == 'Old free-text category'
    for field in ('evidence', 'impact', 'code_url', 'confidence', 'file_path', 'start_line', 'end_line'):
        assert finding[field] is None
    provider.subject = 'other-user'
    assert client.get('/api/reviews', headers=HEADERS).json() == {'reviews': []}
    provider.subject = 'local-1'
    db.scalar(select(MonitoredRepository)).is_active = False
    db.commit()
    assert client.get('/api/reviews', headers=HEADERS).json() == {'reviews': []}


def test_historical_completion_is_not_attested_or_relabelled(context):
    seed(context)
    client, db, *_ = context
    completed = db.scalar(select(Review).where(Review.status == ReviewStatus.COMPLETED))
    completed.summary = 'Legacy placeholder summary is not proof'
    db.commit()
    report = next(r for r in client.get('/api/reviews', headers=HEADERS).json()['reviews'] if r['status'] == 'Completed')
    assert report['analysis_verified'] is False and report['summary'] is None and report['findings'] == []
    db.refresh(completed)
    assert completed.status == ReviewStatus.COMPLETED and completed.analysis_provenance is None


def test_failed_report_returns_only_controlled_error(context):
    from app.reviews.results import ERRORS
    seed(context)
    client, db, *_ = context
    failed = db.scalar(select(Review).where(Review.status == ReviewStatus.FAILED))
    failed.error_code = 'configuration'
    failed.error_message = 'private-token secret payload'
    db.commit()
    response = client.get('/api/reviews', headers=HEADERS)
    assert 'private-token' not in response.text
    report = next(r for r in response.json()['reviews'] if r['status'] == 'Failed')
    assert report['error_message'] == ERRORS['configuration']


def test_validation_evidence_is_scoped_to_the_authorized_review_and_snapshot(context, monkeypatch):
    from uuid import uuid4
    from unittest.mock import Mock

    from app.models import ReviewFinding
    from app.validation import executor
    from app.validation.contracts import SnapshotIdentity
    from app.validation.service import build_report, run_validation
    from test_review_tasks import valid_outcome
    from test_validation import BASE, ENTRY, FAKE_SECRET, RecordingExecutor, SHA, SOURCE, TREE

    seed(context)
    client, db, _, _, provider, *_ = context
    review = db.scalar(select(Review).where(Review.status == ReviewStatus.COMPLETED))
    review.summary = 'Test report'
    review.analysis_provenance = dict(valid_outcome().provenance.model_dump(mode='json'), finding_count=1)
    finding = ReviewFinding(review=review, category='Security', severity='High',
                            title='Unsafe YAML loader', explanation='Unsafe loader at this line.',
                            recommended_action='Use a safe loader.', confidence=0.91,
                            file_path='app.py', start_line=2, end_line=2)
    db.add(finding)
    db.flush()

    identity = SnapshotIdentity(review_id=review.id, repository_id=10, commit_sha=SHA, base_sha=BASE)
    source = Mock()
    source.snapshot_tree_sha.return_value = TREE
    source.snapshot_tree.return_value = [ENTRY]
    source.snapshot_blob.return_value = SOURCE
    monkeypatch.setattr(executor, 'approved_executor', RecordingExecutor)
    execution = run_validation(identity, source, {'app.py'}, lambda: ('octocat/project', FAKE_SECRET), enabled=True)
    record = build_report(execution, [finding]).model_dump(mode='json')
    review.validation_report = record
    db.commit()

    def completed():
        response = client.get('/api/reviews', headers=HEADERS)
        assert response.status_code == 200 and response.headers['Cache-Control'] == 'no-store'
        assert FAKE_SECRET not in response.text and 'javascript:' not in response.text
        return next(row for row in response.json()['reviews'] if row['status'] == 'Completed')

    response = completed()
    assert response['findings'][0]['confidence'] == 0.91
    assessment = response['findings'][0]['validation']
    assert assessment['status'] == 'validated'
    assert response['validation']['enabled'] and response['validation']['attempted']
    ruff, bandit = response['validation']['runs']
    assert ruff['diagnostics'] and assessment['supporting_ids'] == [bandit['diagnostics'][0]['id']]
    assert bandit['version'] == '1.7.9' and bandit['started_at']
    assert response['validation']['snapshot']['commit_sha'] == SHA

    # Altering a scope key or attaching a finding belonging to another review
    # withholds the validation payload, while the verified AI report still works.
    for invalid in (
        record | {'snapshot': record['snapshot'] | {'repository_id': 11}},
        record | {'snapshot': record['snapshot'] | {'commit_sha': 'c' * 40}},
        record | {'assessments': {str(uuid4()): assessment}},
    ):
        review.validation_report = invalid
        db.commit()
        result = completed()
        assert result['analysis_verified'] and result['validation'] is None
        assert result['findings'][0]['validation'] is None

    review.validation_report = record
    db.commit()
    provider.subject = 'other-user'
    assert client.get('/api/reviews', headers=HEADERS).json() == {'reviews': []}
    provider.subject = 'local-1'
    db.scalar(select(MonitoredRepository)).is_active = False
    db.commit()
    assert client.get('/api/reviews', headers=HEADERS).json() == {'reviews': []}


def test_partial_report_and_retry_schedule_are_additive_and_authorized(context):
    from test_review_tasks import valid_outcome

    seed(context)
    client, db, *_ = context
    partial = db.scalar(select(Review).where(Review.status == ReviewStatus.PARTIAL))
    outcome = valid_outcome()
    partial.summary = outcome.output.summary
    partial.analysis_provenance = outcome.provenance.model_dump(mode="json")
    partial.recovery = {"stage": "validation", "stages": {
        "validation": {"status": "unavailable", "code": "validation", "category": "transient", "retry_count": 3},
    }, "dead_letter": {"disposition": "closed", "recovery_actor_id": "internal-actor"}}
    queued = db.scalar(select(Review).where(Review.status == ReviewStatus.QUEUED))
    queued.retry_at = datetime.now(timezone.utc) + timedelta(minutes=2)
    queued.recovery = {"stage": "diff", "stages": {"diff": {"status": "retry_scheduled", "retry_count": 1}}}
    db.commit()
    response = client.get('/api/reviews', headers=HEADERS)
    assert response.status_code == 200 and "internal-actor" not in response.text
    rows = {r["status"]: r for r in response.json()["reviews"]}
    assert rows["Partial"]["analysis_verified"] and rows["Partial"]["summary"] == outcome.output.summary
    assert rows["Partial"]["recovery"]["unavailable_sections"] == ["validation"]
    assert rows["Queued"]["recovery"]["current_stage"] == "diff"
    assert datetime.fromisoformat(rows["Queued"]["recovery"]["next_retry_at"]).utcoffset() == timedelta(0)
    db.scalar(select(MonitoredRepository)).is_active = False
    db.commit()
    assert client.get('/api/reviews', headers=HEADERS).json() == {"reviews": []}
