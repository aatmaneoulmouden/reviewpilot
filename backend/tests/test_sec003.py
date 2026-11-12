"""SEC-003: synthetic credentials, real boundaries, offline HTTP and SQLite."""
import copy
import json
import traceback
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import httpx
import pytest
from sqlalchemy import event, select

from app.config import ReviewAISettings
from app.models import Review, ReviewStatus, ReviewFinding, ConnectionStatus, GitHubConnection
from app.reviews import provider, tasks
from app.reviews.results import ReviewProcessingError, ERRORS
from app.security.screening import Screening, ScreeningError, screen_model
from test_review_processing import pipeline, settings, SHA, FINDING
from test_review_tasks import context, valid_outcome
from test_stage2_integration import subscriber_client

GITHUB = 'ghp_' + 'S' * 36
OPENAI = 'sk-proj-' + 'S' * 48
AWS = 'AKIA' + 'S' * 16
PRIVATE = '-----BEGIN RSA PRIVATE KEY-----\nSYNTHETIC-MATERIAL\n-----END RSA PRIVATE KEY-----'


@pytest.mark.parametrize('category,text,secret', [
    ('GITHUB_TOKEN', GITHUB, GITHUB),
    ('GITHUB_TOKEN', 'github_pat_' + 'S' * 60, 'github_pat_' + 'S' * 60),
    ('GITHUB_TOKEN', 'ghs_' + 'S' * 36, 'ghs_' + 'S' * 36),
    ('OPENAI_KEY', OPENAI, OPENAI), ('AWS_KEY', AWS, AWS),
    ('CLOUD_KEY', 'AIza' + 'S' * 35, 'AIza' + 'S' * 35),
    ('CLOUD_KEY', 'xoxb-' + 'S' * 32, 'xoxb-' + 'S' * 32),
    ('URL_CREDENTIAL', 'postgresql://tester:synthetic-pass@db.invalid/app', 'tester:synthetic-pass'),
    ('URL_CREDENTIAL', 'https://tester:synthetic-pass@host.invalid/path', 'tester:synthetic-pass'),
    ('PRIVATE_KEY', PRIVATE, PRIVATE),
    ('AUTHORIZATION', 'Authorization: Bearer synthetic-token-value', 'synthetic-token-value'),
    ('AUTHORIZATION', 'Authorization: Basic c3ludGhldGljOnBhc3M=', 'c3ludGhldGljOnBhc3M='),
    ('SECRET_ASSIGNMENT', 'AWS_SECRET_ACCESS_KEY="synthetic-secret-value"', 'synthetic-secret-value'),
    ('SECRET_ASSIGNMENT', 'PASSWORD = "synthetic-pass"', 'synthetic-pass'),
    ('SECRET_ASSIGNMENT', 'api_key: synthetic-value', 'synthetic-value'),
    ('SECRET_ASSIGNMENT', 'client_secret = "synthetic-value"', 'synthetic-value'),
    ('SECRET_ASSIGNMENT', 'AccountKey=synthetic-value;', 'synthetic-value'),
    ('CONNECTION_SECRET', '?sig=synthetic-signature&rest=1', 'synthetic-signature'),
])
def test_t001_t005_supported_categories(category, text, secret):
    result = Screening().text(text)
    assert result.detected and any(d.category == category for d in result.detections)
    assert secret not in result.text and '[REDACTED:' in result.text
    assert secret not in repr(result) and secret not in repr(result.detections)
    assert result.text.count('\n') == text.count('\n')
    assert Screening().text(result.text).text == result.text
    if '://' in text:
        assert '@' in result.text and text.split('@')[1] in result.text


def test_t006_multiple_overlapping_repeated_and_multiline():
    text = f'OPENAI_API_KEY="{OPENAI}"\n+token="{GITHUB}"\n+{PRIVATE.replace(chr(10), chr(10) + "+")}\n{GITHUB}'
    result = Screening().text(text)
    for secret in [OPENAI, GITHUB, 'SYNTHETIC-MATERIAL']:
        assert secret not in result.text
    assert result.text.count('\n') == text.count('\n')
    assert len(result.detections) == 4
    assert all(a.end <= b.start for a, b in zip(result.detections, result.detections[1:]))


def test_t007_normal_code_is_unchanged(pipeline):
    _, identity, state = pipeline
    tasks.review_pull_request.run(str(identity))
    source = json.loads(json.loads(state['ai_calls'][0].content)['input'])
    assert source['files'][0]['patch'] == state['comparison']['files'][0]['patch']
    assert source['description'] == state['metadata']['body']
    assert not Screening().text('def add(a, b):\n    return a + b').detected


@pytest.mark.parametrize('source', ['title', 'description', 'patch', 'path', 'status'])
def test_t002_t008_t009_all_outbound_fields(pipeline, source):
    _, identity, state = pipeline
    if source in {'title', 'description'}:
        state['metadata']['body' if source == 'description' else 'title'] = f'API_KEY="{OPENAI}"'
    elif source == 'patch':
        state['comparison']['files'][0]['patch'] = f'@@ -1 +1 @@\n-old\n+API_KEY="{OPENAI}"'
    elif source == 'path':
        state['comparison']['files'][0]['filename'] = f'{OPENAI}.py'
        state['output'] = dict(state['output'], findings=[])
    else:
        state['comparison']['files'][0]['status'] = OPENAI
    tasks.review_pull_request.run(str(identity))
    payload = json.loads(state['ai_calls'][0].content)
    assert OPENAI not in json.dumps(payload) and '[REDACTED:' in payload['input']
    if source == 'patch':
        assert json.loads(payload['input'])['files'][0]['patch'].startswith('@@ -1 +1 @@\n-old\n+API_KEY=')


def test_t010_t011_t015_pipeline_screens_before_writes_and_api(pipeline):
    sessions, identity, state = pipeline
    state['metadata']['body'] = f'password="synthetic-unstructured-pass" {GITHUB}'
    state['comparison']['files'][0]['patch'] = f'@@ -1 +1 @@\n-old\n+API_KEY="{OPENAI}"'
    state['output'] = copy.deepcopy(state['output'])
    state['output']['summary'] = f'The value synthetic-unstructured-pass and {OPENAI} must be removed.'
    text_fields = ['title', 'explanation', 'evidence', 'impact', 'recommended_action']
    for key in text_fields:
        state['output']['findings'][0][key] = GITHUB
    observed = []
    def before_flush(db, *_):
        for row in list(db.new) + list(db.dirty):
            if isinstance(row, Review):
                text = row.summary or ''
            elif isinstance(row, ReviewFinding):
                text = json.dumps({key: getattr(row, key) for key in text_fields})
            else:
                continue
            for secret in [OPENAI, GITHUB, 'synthetic-unstructured-pass']:
                assert secret not in text
            observed.append(text)
    event.listen(sessions.class_, 'before_flush', before_flush)
    try:
        tasks.review_pull_request.run(str(identity))
    finally:
        event.remove(sessions.class_, 'before_flush', before_flush)
    assert observed and len(state['ai_calls']) == 1
    assert GITHUB not in state['ai_calls'][0].content.decode()
    with sessions() as db:
        row = db.get(Review, identity)
        assert row.status == ReviewStatus.COMPLETED and row.findings and '[REDACTED:' in row.summary
    with subscriber_client(sessions, identity) as client:
        response = client.get('/api/reviews')
        assert response.status_code == 200 and response.json()['reviews'][0]['analysis_verified']
        for secret in [OPENAI, GITHUB, 'synthetic-unstructured-pass']:
            assert secret not in response.text


@pytest.mark.parametrize('failure', ['input', 'output', 'persistence'])
def test_t012_t013_t014_failure_is_closed_and_logs_safe(pipeline, monkeypatch, caplog, failure):
    sessions, identity, state = pipeline
    state['metadata']['body'] = GITHUB
    if failure == 'input':
        monkeypatch.setattr(Screening, 'tree', Mock(side_effect=RuntimeError(GITHUB)))
    elif failure == 'output':
        monkeypatch.setattr(provider, 'screen_model', Mock(side_effect=RuntimeError(GITHUB)))
    else:
        monkeypatch.setattr(tasks, 'screen_model', Mock(side_effect=RuntimeError(GITHUB)))
    with pytest.raises(RuntimeError) as error:
        tasks.review_pull_request.run(str(identity))
    assert str(error.value) == ERRORS['screening']
    assert GITHUB not in ''.join(traceback.format_exception(error.value))
    assert GITHUB not in caplog.text and 'error_category=screening' in caplog.text
    assert len(state['ai_calls']) == (failure != 'input')
    with sessions() as db:
        row = db.get(Review, identity)
        assert row.status == ReviewStatus.FAILED and row.error_code == 'screening'
        assert row.summary is None and not row.findings and row.analysis_provenance is None
    with subscriber_client(sessions, identity) as client:
        response = client.get('/api/reviews')
        assert response.status_code == (503 if failure == 'input' else 200)
        assert GITHUB not in response.text


def test_t014_provider_exception_does_not_reach_celery_traceback(pipeline, caplog):
    _, identity, state = pipeline
    state['metadata']['body'] = GITHUB
    state['timeout'] = True
    with pytest.raises(RuntimeError) as error:
        tasks.review_pull_request.apply(args=[str(identity)], throw=True)
    assert GITHUB not in ''.join(traceback.format_exception(error.value)) + caplog.text
    assert 'private credentials' not in caplog.text


def test_t016_direct_boundary_and_duplicate_workflow(pipeline):
    _, identity, state = pipeline
    state['metadata']['body'] = GITHUB
    tasks.review_pull_request.run(str(identity))
    tasks.review_pull_request.run(str(identity))
    assert len(state['ai_calls']) == 1 and GITHUB not in state['ai_calls'][0].content.decode()
    seen = []
    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(503)
    with pytest.raises(ReviewProcessingError):
        provider.request_review(ReviewAISettings('synthetic-auth', 'configured-model'),
                                json.dumps({'title': GITHUB}), httpx.MockTransport(handler), before_send=lambda: None)
    assert len(seen) == 1 and GITHUB not in json.dumps(seen)


def test_t017_historical_reviews_sanitized_without_mutation(pipeline):
    sessions, identity, _ = pipeline
    outcome = valid_outcome([dict(FINDING, file_path=GITHUB + '.py', explanation=GITHUB)])
    with sessions() as db:
        row = db.get(Review, identity)
        row.status = ReviewStatus.COMPLETED
        row.summary = GITHUB
        row.pull_request.title = OPENAI
        row.analysis_provenance = outcome.provenance.model_dump(
            mode='json', exclude={'prompt_version', 'finding_schema_version'},
        )
        db.add(ReviewFinding(review=row, **outcome.output.findings[0].model_dump(exclude={'evidence', 'impact'})))
        db.commit()
    with subscriber_client(sessions, identity) as client:
        response = client.get('/api/reviews')
        assert response.status_code == 200 and '[REDACTED:' in response.text
        assert GITHUB not in response.text and OPENAI not in response.text
    with sessions() as db:
        assert db.get(Review, identity).summary == GITHUB


def test_t017_api_screen_failure_is_controlled(pipeline, monkeypatch):
    sessions, identity, _ = pipeline
    from app.reviews import routes
    monkeypatch.setattr(routes, 'screen_model', Mock(side_effect=ValueError(GITHUB)))
    with subscriber_client(sessions, identity) as client:
        response = client.get('/api/reviews')
        assert response.status_code == 503 and GITHUB not in response.text


@pytest.mark.parametrize('text', ['x' * 256_001, '\ud800', '\x00',
                                  '-----BEGIN PRIVATE KEY-----\nunfinished',
                                  'password: |\n  synthetic-value'])
def test_t018_large_malformed_or_unsafe_text(text):
    with pytest.raises(ScreeningError) as error:
        Screening().text(text)
    assert str(error.value) == 'Sensitive content could not be safely screened.'


@pytest.mark.parametrize('source', ['not json', json.dumps({'body': 'x' * 80_001}),
                                    json.dumps({'body': '-----BEGIN PRIVATE KEY-----\nunfinished'})])
def test_t018_boundary_never_forwards_malformed_or_oversized(source):
    handler = Mock()
    with pytest.raises(ReviewProcessingError) as error:
        provider.request_review(ReviewAISettings('synthetic-auth', 'configured-model'), source,
                                httpx.MockTransport(handler), before_send=lambda: None)
    assert error.value.code == 'screening'
    handler.assert_not_called()


def test_t018_match_depth_and_size_budgets():
    with pytest.raises(ScreeningError):
        Screening().text(('password=synthetic-value\n') * 513)
    with pytest.raises(ScreeningError):
        Screening(max_total_bytes=10).tree(['123456', '123456'])
    tree = 'normal'
    for _ in range(18):
        tree = [tree]
    with pytest.raises(ScreeningError):
        Screening().tree(tree)
    difficult = 'x' * 79_000 + '\npassword="' + 'S' * 6000 + '"'
    assert 'S' * 6000 not in Screening().text(difficult).text


def test_t019_revoked_authorization_still_denies_history(pipeline):
    sessions, identity, state = pipeline
    with sessions() as db:
        db.scalar(select(GitHubConnection)).status = ConnectionStatus.DISCONNECTED
        db.commit()
    with subscriber_client(sessions, identity) as client:
        assert client.get('/api/reviews').json() == {'reviews': []}
    with pytest.raises(RuntimeError, match='Reconnect'):
        tasks.review_pull_request.run(str(identity))
    assert not state['ai_calls'] and not state['github_calls']


def test_t020_concurrent_operations_keep_known_values_local():
    def process(index):
        secret = f'synthetic-password-{index:04d}'
        other = f'synthetic-password-{(index + 1) % 8:04d}'
        screening = Screening()
        screening.text(f'password="{secret}"')
        result = screen_model(valid_outcome().output.model_copy(update={'summary': f'{secret} {other}'}), screening)
        assert secret not in result.summary and other in result.summary
        assert 'synthetic-password' not in repr(screening)
        return result.summary
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert len(list(pool.map(process, range(8)))) == 8


def test_known_value_in_later_input_field_also_removed_from_earlier_field():
    seen = []
    def handler(request):
        seen.append(json.loads(request.content)['input'])
        return httpx.Response(503)
    with pytest.raises(ReviewProcessingError):
        provider.request_review(ReviewAISettings('synthetic-auth', 'configured-model'),
            json.dumps({'title': 'synthetic-literal-value', 'body': 'password="synthetic-literal-value"'}),
            httpx.MockTransport(handler), before_send=lambda: None)
    assert 'synthetic-literal-value' not in seen[0]


def test_known_value_cannot_corrupt_generated_placeholders():
    screening = Screening()
    result = screening.text('password="SECRET"').text
    assert screening.text(result).text == result


def test_t020_concurrent_provider_calls_keep_input_output_secrets_local():
    def process(index):
        secret = f'synthetic-password-{index:04d}'
        other = f'synthetic-password-{(index + 1) % 8:04d}'
        def handler(request):
            payload = json.loads(request.content)
            assert secret not in payload['input']
            output = {'commit_sha': SHA, 'summary': f'{secret} {other}', 'findings': []}
            return httpx.Response(200, json={'id': 'resp_test', 'status': 'completed', 'output': [
                {'type': 'message', 'status': 'completed', 'content': [
                    {'type': 'output_text', 'text': json.dumps(output)}]}]})
        output, _ = provider.request_review(ReviewAISettings('synthetic-auth', 'configured-model'),
            json.dumps({'description': f'password="{secret}"'}), httpx.MockTransport(handler), before_send=lambda: None)
        assert secret not in output.summary and other in output.summary
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(process, range(8)))


@pytest.mark.parametrize('action', ['opened', 'synchronize', 'reopened'])
def test_t015_t016_signed_webhook_to_safe_persistence_and_inbox(pipeline, monkeypatch, action):
    from uuid import UUID
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.database import get_db
    from app.webhooks.routes import router
    from test_github_webhooks import PAYLOAD, SECRET, send

    sessions, identity, state = pipeline
    with sessions() as db:
        db.delete(db.get(Review, identity))
        db.commit()
    state['metadata']['title'] = OPENAI
    state['metadata']['body'] = GITHUB
    state['output'] = dict(state['output'], summary=GITHUB)
    payload = copy.deepcopy(PAYLOAD)
    payload['action'] = action
    payload['number'] = payload['pull_request']['number'] = 1
    payload['pull_request']['title'] = OPENAI
    app = FastAPI()
    app.include_router(router)
    def database():
        with sessions() as db:
            yield db
    app.dependency_overrides[get_db] = database
    monkeypatch.setenv('GITHUB_WEBHOOK_SECRET', SECRET)
    monkeypatch.setattr(tasks.review_pull_request, 'delay', tasks.review_pull_request.run)
    with TestClient(app) as client:
        response = send((client,), payload)
        assert response.status_code == 202 and response.json()['status'] == 'accepted'
        new_id = UUID(response.json()['review_id'])
        # A redelivery cannot bypass screening or create a second provider request.
        assert send((client,), payload).status_code == 202
    assert len(state['ai_calls']) == 1
    assert GITHUB not in state['ai_calls'][0].content.decode()
    assert OPENAI not in state['ai_calls'][0].content.decode()
    with sessions() as db:
        row = db.get(Review, new_id)
        assert row.status == ReviewStatus.COMPLETED and GITHUB not in row.summary
    with subscriber_client(sessions, new_id) as client:
        response = client.get('/api/reviews')
        assert response.status_code == 200 and GITHUB not in response.text and OPENAI not in response.text


@pytest.mark.parametrize('patch', [
    f'@@ -1 +1 @@\n-old\n+token="{GITHUB}"',
    f'@@ -1 +1 @@\n-token="{GITHUB}"\n+new',
    f'@@ -1,2 +1,2 @@\n token="{GITHUB}"\n-old\n+new',
])
def test_added_deleted_and_unchanged_diff_lines_are_screened(pipeline, patch):
    _, identity, state = pipeline
    state['comparison']['files'][0]['patch'] = patch
    tasks.review_pull_request.run(str(identity))
    safe = json.loads(json.loads(state['ai_calls'][0].content)['input'])['files'][0]['patch']
    assert GITHUB not in safe and safe.count('\n') == patch.count('\n')
    assert [line[:1] for line in safe.splitlines()] == [line[:1] for line in patch.splitlines()]


def test_private_key_in_serialized_diff_is_screened_before_provider(pipeline):
    _, identity, state = pipeline
    state['comparison']['files'][0].update(
        patch='@@ -1 +1,3 @@\n-old\n+' + PRIVATE.replace('\n', '\n+'), additions=3)
    tasks.review_pull_request.run(str(identity))
    safe = json.loads(json.loads(state['ai_calls'][0].content)['input'])['files'][0]['patch']
    assert 'SYNTHETIC-MATERIAL' not in safe and 'BEGIN RSA' not in safe
    assert safe.count('\n') == 4 and '[REDACTED:PRIVATE_KEY]' in safe


@pytest.mark.parametrize('text', [
    'Bearer ' + 'S' * 6000,
    'postgresql://tester:' + 'S' * 6000 + '@db.invalid/app',
    '?sig=' + 'S' * 6000,
])
def test_long_credential_values_are_fully_redacted(text):
    result = Screening().text(text)
    assert 'S' * 4 not in result.text and result.detected
