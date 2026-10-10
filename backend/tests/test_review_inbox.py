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
