"""Validated integration gaps; real routes, ORM, processor and provider adapter."""
import copy
import hashlib
import json
import os
from pathlib import Path
from uuid import UUID, uuid4
from datetime import timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models import (Review, ReviewStatus, ReviewFinding, User, MonitoredRepository,
                        Repository, PullRequest, GitHubConnection)
from app.reviews import tasks
from app.reviews.results import ERRORS
from app.reviews.routes import router
from test_review_processing import pipeline, context, settings, SHA, FINDING
from test_github_webhooks import (context as webhook_context, intake_github, monitor, send, routes as webhook_routes)
from test_review_inbox import (context as inbox_context, monitored_context, github_context, seed)
from test_review_tasks import valid_outcome
from test_github import HEADERS, connect, REPOSITORY
from test_monitored_repositories import put, SECOND


def test_it001_publish_observes_independent_committed_session(webhook_context, monkeypatch):
    _, db = webhook_context
    monitor(db)
    observed = []

    def publish(identity):
        # Independent connection: the request's identity map cannot prove durability.
        with Session(db.bind) as observer:
            row = observer.get(Review, UUID(identity))
            assert row.status == ReviewStatus.QUEUED
            assert row.commit_sha == SHA and row.github_delivery_id == 'delivery-1'
            observed.append(identity)

    monkeypatch.setattr(webhook_routes.review_pull_request, 'delay', publish)
    assert send(webhook_context).status_code == 202
    assert len(observed) == 1


def subscriber_client(sessions, identity):
    app = FastAPI()
    app.include_router(router)
    with sessions() as db:
        review = db.get(Review, identity)
        user_id = db.scalar(select(MonitoredRepository.user_id).where(
            MonitoredRepository.repository_id == review.pull_request.repository_id))
    def database():
        with sessions() as db:
            yield db
    def user():
        with sessions() as db:
            return db.get(User, user_id)
    app.dependency_overrides[get_db] = database
    app.dependency_overrides[get_current_user] = user
    return TestClient(app)


@pytest.mark.parametrize('empty', [False, True])
def test_it002_running_observer_and_provenance(pipeline, monkeypatch, empty):
    from app.reviews import service
    sessions, identity, state = pipeline
    if empty: state['output']['findings'] = []
    original = service.request_review
    def provider(config, context, **kwargs):
        with sessions() as observer:
            row = observer.get(Review, identity)
            assert row.status == ReviewStatus.RUNNING and row.started_at is not None
            assert row.completed_at is None and row.summary is None
        return original(config, context, **kwargs)
    monkeypatch.setattr(service, 'request_review', provider)
    tasks.review_pull_request.run(str(identity))
    tasks.review_pull_request.run(str(identity))
    assert len(state['ai_calls']) == 1
    request = json.loads(state['ai_calls'][0].content)
    with sessions() as db:
        row = db.get(Review, identity)
        assert row.status == ReviewStatus.COMPLETED and row.completed_at >= row.started_at
        assert row.commit_sha == SHA and row.pull_request.head_sha != SHA
        assert row.analysis_provenance['response_id'] == 'resp_test'
        assert row.analysis_provenance['context_sha256'] == hashlib.sha256(request['input'].encode()).hexdigest()
        assert row.analysis_provenance['finding_count'] == len(row.findings) == (0 if empty else 1)
    with subscriber_client(sessions, identity) as client:
        report = client.get('/api/reviews').json()['reviews'][0]
        assert report['analysis_verified'] is True
        assert report['summary'] == state['output']['summary']


@pytest.mark.parametrize('variant,code,calls', [('head', 'snapshot', 0), ('patch', 'context', 0),
                                              ('429', 'provider', 1), ('line', 'output', 1),
                                              ('flush', 'persistence', 1)])
def test_it003_failures_through_real_pipeline_and_inbox(pipeline, monkeypatch, variant, code, calls):
    sessions, identity, state = pipeline
    state['output'] = copy.deepcopy(state['output'])
    if variant == 'head': state['move_after'] = True
    elif variant == 'patch': del state['comparison']['files'][0]['patch']
    elif variant == '429': state['ai_status'] = 429
    elif variant == 'line': state['output']['findings'][0]['start_line'] = state['output']['findings'][0]['end_line'] = 9
    elif variant == 'flush':
        session = sessions()
        original = session.flush
        failed = False
        def flush(*args, **kwargs):
            nonlocal failed
            original(*args, **kwargs)
            if not failed and any(isinstance(row, Review) and row.analysis_provenance for row in session.identity_map.values()):
                failed = True
                raise RuntimeError('INJECTED-CREDENTIAL-PAYLOAD')
        monkeypatch.setattr(session, 'flush', flush)
        monkeypatch.setattr(tasks, 'SessionLocal', lambda: session)
    with pytest.raises(RuntimeError) as error:
        tasks.review_pull_request.run(str(identity))
    assert str(error.value) == ERRORS[code] and error.value.__suppress_context__
    assert len(state['ai_calls']) == calls
    with sessions() as db:
        row = db.get(Review, identity)
        assert row.status == ReviewStatus.FAILED and row.completed_at is not None
        assert row.error_code == code
        assert row.summary is None and row.analysis_provenance is None
        assert db.query(ReviewFinding).count() == 0
    with subscriber_client(sessions, identity) as client:
        response = client.get('/api/reviews')
        report = response.json()['reviews'][0]
        assert report['error_message'] == ERRORS[code]
        assert not report['analysis_verified'] and report['summary'] is None and report['findings'] == []
        assert 'INJECTED-CREDENTIAL-PAYLOAD' not in response.text


def test_it004_cap_tie_order_scope_and_api_to_ui_evidence(inbox_context):
    seed(inbox_context)
    client, db, _, _, provider, *_ = inbox_context
    completed = db.scalar(select(Review).where(Review.status == ReviewStatus.COMPLETED))
    legacy = Review(pull_request_id=completed.pull_request_id, commit_sha=SHA,
                    status=ReviewStatus.COMPLETED, summary='UNVERIFIED-CONTENT')
    db.add(legacy)
    legacy_finding = ReviewFinding(review=legacy, **valid_outcome([FINDING]).output.findings[0].model_dump())
    db.add(legacy_finding)
    with_finding = valid_outcome([FINDING])
    report = Review(pull_request_id=completed.pull_request_id, commit_sha=SHA, status=ReviewStatus.COMPLETED,
                    summary=with_finding.output.summary, analysis_provenance=with_finding.provenance.model_dump(mode='json'))
    db.add(ReviewFinding(review=report, **with_finding.output.findings[0].model_dump()))
    outcome = valid_outcome()
    completed.summary = outcome.output.summary
    completed.analysis_provenance = outcome.provenance.model_dump(mode='json')
    db.commit()
    # Export actual API rows for rendering through the real React component.
    response = client.get('/api/reviews', headers=HEADERS)
    assert 'UNVERIFIED-CONTENT' not in response.text
    evidence = Path(__file__).resolve().parents[2] / 'docs/testing/evidence/inbox-response.json'
    if evidence_dir := os.getenv('REVIEWPILOT_TEST_EVIDENCE_DIR'):
        evidence = Path(evidence_dir) / evidence.name
        evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text(json.dumps(response.json(), indent=2) + '\n')
    pr_id = completed.pull_request_id
    now = max(row.created_at for row in db.scalars(select(Review))) + timedelta(seconds=1)
    ids = [uuid4() for _ in range(105)]
    for identity in ids:
        db.add(Review(id=identity, pull_request_id=pr_id, commit_sha=SHA, created_at=now))
    # R2 is inactive A; R3 is B-only and must never leak to A.
    a = db.scalar(select(User).where(User.auth_subject == 'local-1'))
    provider.subject = 'other-user'
    assert client.get('/api/reviews', headers=HEADERS).json() == {'reviews': []}
    b = db.scalar(select(User).where(User.auth_subject == 'other-user'))
    for index, user, active in [(20, a, False), (30, b, True)]:
        repo = Repository(github_repository_id=index, name=f'r{index}', owner_login='test',
                          full_name=f'test/r{index}', github_url=f'https://github.com/test/r{index}')
        pr = PullRequest(repository=repo, number=1, base_branch='main', head_branch='test',
                         head_sha=SHA, github_url=f'https://github.com/test/r{index}/pull/1')
        db.add(MonitoredRepository(user=user, repository=repo, is_active=active))
        db.add(Review(pull_request=pr, commit_sha=SHA))
    db.commit()
    assert client.get('/api/reviews', headers=HEADERS).json() == {'reviews': []}  # Legacy unbound row
    provider.subject = 'local-1'
    rows = client.get('/api/reviews', headers=HEADERS).json()['reviews']
    assert len(rows) == 100 and {r['repository'] for r in rows} == {'octocat/project'}
    expected = [str(i) for i in sorted(ids, reverse=True)]
    assert [r['id'] for r in rows] == expected[:100]
    assert [r['id'] for r in client.get('/api/reviews?limit=2', headers=HEADERS).json()['reviews']] == expected[:2]


def test_it005_combined_replacement_preserves_other_user(inbox_context):
    connect(inbox_context)
    client, db, responses, _, provider, *_ = inbox_context
    responses[('GET', '/user/installations/789/repositories')] = (200, {'repositories': [REPOSITORY, SECOND], 'total_count': 2})
    provider.subject = 'other-user'
    connect(inbox_context)
    assert put(inbox_context, [20]).status_code == 200
    b_selection = db.scalar(select(MonitoredRepository))
    b_id = b_selection.id
    provider.subject = 'local-1'
    assert [r['id'] for r in put(inbox_context, [10, 20, 20]).json()['repositories']] == [10, 20]
    before = client.get('/api/repositories/monitored', headers=HEADERS).json()
    assert put(inbox_context, [10, 30]).status_code == 403
    assert client.get('/api/repositories/monitored', headers=HEADERS).json() == before
    assert put(inbox_context, []).json() == {'repositories': []}
    provider.subject = 'other-user'
    assert [r['id'] for r in client.get('/api/repositories/monitored', headers=HEADERS).json()['repositories']] == [20]
    assert db.get(MonitoredRepository, b_id).is_active


def test_it003_failure_recording_outage_can_strand_running(pipeline, monkeypatch):
    sessions, identity, state = pipeline
    session = sessions()
    original = session.commit
    def commit():
        if state["ai_calls"]:
            raise RuntimeError('INJECTED-DATABASE-CREDENTIAL')
        original()
    monkeypatch.setattr(session, 'commit', commit)
    monkeypatch.setattr(tasks, 'SessionLocal', lambda: session)
    with pytest.raises(RuntimeError) as error:
        tasks.review_pull_request.run(str(identity))
    assert str(error.value) == ERRORS['persistence']
    with sessions() as db:
        row = db.get(Review, identity)
        assert row.status == ReviewStatus.RUNNING and row.completed_at is None
        assert row.summary is None and row.analysis_provenance is None and not row.findings
    assert len(state['ai_calls']) == 1
