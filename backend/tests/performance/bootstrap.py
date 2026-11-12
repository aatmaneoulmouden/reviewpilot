"""Separate API/worker process using real application components, fake HTTP only.

Never imported by deployment code. Launched only by the opt-in performance suite.
"""
import json
import os
from pathlib import Path
import sys
import time

import httpx
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives import serialization
from sqlalchemy import event

# A subprocess cannot inherit pytest's dotenv guard.
os.environ['PYTHON_DOTENV_DISABLED'] = '1'
assert os.environ['DATABASE_URL'] == 'postgresql://test:test@127.0.0.1:55432/reviewpilot_test'
assert os.environ['REDIS_URL'] == 'redis://127.0.0.1:56379/0'
from app.database import engine
from app.config import GitHubSettings, ReviewAISettings
from app.github.service import GitHubService
from app.reviews import service, provider
from fixtures import context_fixture, SHA

logdir = Path(os.environ['STAGE2_METRICS_DIR'])

def record(kind, **data):
    # Each prefork process has its own append-only file; synthetic metadata only.
    with (logdir / f'process-{os.getpid()}.jsonl').open('a') as file:
        file.write(json.dumps({'kind': kind, 'time': time.time(), **data}) + '\n')


def wait_for_release(name):
    gate = logdir / name
    deadline = time.monotonic() + 25
    while gate.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not gate.exists(), f'Synthetic gate timed out: {name}'


@event.listens_for(engine, 'before_cursor_execute')
def before(connection, cursor, statement, parameters, context, executemany):
    context.stage2_start = time.perf_counter()


@event.listens_for(engine, 'after_cursor_execute')
def after(connection, cursor, statement, parameters, context, executemany):
    record('sql', seconds=time.perf_counter() - context.stage2_start)

# Measure pool acquisition inclusive of pre-ping (without changing application pool).
_original_connect = engine.pool.connect

def pool_connect():
    start = time.perf_counter()
    result = _original_connect()
    record('pool', seconds=time.perf_counter() - start)
    return result
engine.pool.connect = pool_connect

key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                        serialization.NoEncryption()).decode()
settings = GitHubSettings(123, pem, user_token_key=os.environ["GITHUB_USER_TOKEN_KEY"])


def workload_size(number):
    if number <= 30:
        return 4000, 1
    if number <= 70:
        return 30000, 15
    return 79500, 40


def github_http(request):
    if request.url.path == '/app/installations/789':
        return httpx.Response(200, json={'id': 789, 'app_id': 123,
                                         'account': {'id': 1, 'login': 'owner', 'type': 'User'}})
    assert request.headers['authorization'] == 'Bearer synthetic-user-token'
    if request.url.path == '/user/installations/789/repositories':
        return httpx.Response(200, json={'total_count': 1, 'repositories': [{
            'id': 10, 'name': 'project', 'full_name': 'owner/project', 'owner': {'login': 'owner'},
            'private': True, 'html_url': 'https://github.com/owner/project', 'archived': False,
            'disabled': False,
        }]})
    if '/pulls/' in request.url.path:
        number = int(request.url.path.rsplit('/', 1)[1])
        metadata, _ = context_fixture(*workload_size(number))
        metadata['number'] = number
        return httpx.Response(200, json=metadata)
    if '/compare/' in request.url.path:
        # For a compare request, recover class via per-process last metadata request.
        record('comparison')
        wait_for_release('hold-comparison')
        _, comparison = context_fixture(*last_size)
        return httpx.Response(200, json=comparison)
    raise AssertionError('Unexpected synthetic GitHub request')

last_size = (4000, 1)
def github_handler(request):
    global last_size
    if '/pulls/' in request.url.path:
        number = int(request.url.path.rsplit('/', 1)[1])
        last_size = workload_size(number)
    record('github')
    return github_http(request)


def ai_handler(request):
    payload = json.loads(request.content)
    context = json.loads(payload['input'])
    assert payload['store'] is False and payload['max_output_tokens'] == 6000
    assert payload['text']['format']['strict'] is True and 'tools' not in payload
    record('provider', context_sha256=__import__('hashlib').sha256(payload['input'].encode()).hexdigest())
    wait_for_release('hold-provider')
    time.sleep(0.5)
    findings = []
    if len(context['files']) == 40:
        findings = [{'category': 'Correctness', 'severity': 'High', 'file_path': f'file{i}.py',
                     'start_line': 1, 'end_line': 1, 'title': 'Synthetic finding',
                     'explanation': 'Synthetic bounded output.', 'recommended_action': 'Validate input.',
                     'evidence': 'The synthetic input reaches a calculation.',
                     'impact': 'An invalid input could interrupt the calculation.',
                     'confidence': 0.9} for i in range(30)]
    output = {'commit_sha': SHA, 'summary': 'Synthetic analysis completed.', 'findings': findings}
    return httpx.Response(200, json={'id': 'resp_perf', 'status': 'completed', 'output': [
        {'type': 'message', 'status': 'completed', 'content': [{'type': 'output_text', 'text': json.dumps(output)}]}]})

from app.github import routes as github_routes

github_routes.get_github_service = lambda: GitHubService(settings, httpx.MockTransport(github_handler))
service.get_github_settings = lambda: settings
service.GitHubService = lambda _: GitHubService(settings, httpx.MockTransport(github_handler))
service.get_review_ai_settings = lambda: ReviewAISettings('synthetic-api-key', 'synthetic-model')
service.request_review = lambda config, context, **kwargs: provider.request_review(config, context, httpx.MockTransport(ai_handler), **kwargs)

record('configuration', pool_size=engine.pool.size(), max_overflow=engine.pool._max_overflow,
       mode=sys.argv[1], worker_concurrency=4 if sys.argv[1] == 'worker' else None)
if sys.argv[1] == 'api':
    import uvicorn
    from app.main import app
    uvicorn.run(app, host='127.0.0.1', port=58000, access_log=False, log_level='warning')
elif sys.argv[1] == 'worker':
    if sys.platform == 'darwin':
        # Billiard defaults to spawn on macOS. Inherit the synthetic HTTP
        # transports and the task registry as the Linux prefork worker does.
        from billiard import set_start_method
        set_start_method('fork', force=True)
    from app.celery_app import celery_app
    celery_app.worker_main(['worker', '--concurrency=4', '--pool=prefork', '--loglevel=WARNING', '--without-gossip', '--without-mingle'])
elif sys.argv[1] == 'beat':
    from app.celery_app import celery_app
    celery_app.Beat(loglevel='INFO', schedule=str(logdir / 'beat-schedule')).run()
else:
    raise SystemExit('Unknown synthetic process role')
