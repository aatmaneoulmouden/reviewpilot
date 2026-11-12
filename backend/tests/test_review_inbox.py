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
    assert [review['status'] for review in reviews] == ['Failed', 'Completed', 'Running', 'Queued']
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
