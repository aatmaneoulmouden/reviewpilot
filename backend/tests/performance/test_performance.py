"""PT-001/PT-002 real-process loads plus independently runnable size boundaries."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import json
import os
from pathlib import Path
import random
import signal
import subprocess
import sys
import threading
import time

from cryptography.fernet import Fernet
import httpx
import pytest
import redis
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from app.models import (User, Repository, MonitoredRepository, GitHubConnection,
                        PullRequest, Review, ReviewStatus)
from app.reviews import tasks
from app.reviews.results import ERRORS
from test_review_processing import pipeline, context, settings
from test_github_webhooks import PAYLOAD, SECRET
from fixtures import context_fixture, SHA

HERE = Path(__file__).parent
EVIDENCE = Path(os.environ.get('REVIEWPILOT_TEST_EVIDENCE_DIR', HERE.parents[2] / 'docs/testing/evidence'))
DB = 'postgresql://test:test@127.0.0.1:55432/reviewpilot_test'
USER_TOKEN_KEY = Fernet.generate_key()
BROKER = 'redis://127.0.0.1:56379/0'
COMPOSE = ['docker', 'compose', '-f', str(HERE / 'compose.yaml')]


def compose_output(*args):
    return subprocess.check_output([*COMPOSE, *args], text=True, timeout=30).strip()


def percentiles(values):
    values = sorted(values)
    if not values: return {}
    return {f'p{p}': values[max(0, __import__('math').ceil(len(values) * p / 100) - 1)] for p in (50, 95, 99)}


def save(name, data):
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / name).write_text(json.dumps(data, indent=2) + '\n')


@pytest.mark.parametrize('size,count,eligible', [(80000, 40, True), (80001, 40, False),
                                               (4000, 40, True), (4000, 41, False)])
def test_pt002_exact_boundaries(pipeline, size, count, eligible):
    sessions, identity, state = pipeline
    state['metadata'], state['comparison'] = context_fixture(size, count)
    state['output']['findings'] = []
    started = time.perf_counter()
    if eligible:
        tasks.review_pull_request.run(str(identity))
    else:
        with pytest.raises(RuntimeError) as error:
            tasks.review_pull_request.run(str(identity))
        assert str(error.value) == ERRORS['context']
    elapsed = time.perf_counter() - started
    assert len(state['ai_calls']) == int(eligible)
    with sessions() as db:
        row = db.get(Review, identity)
        assert row.status == (ReviewStatus.COMPLETED if eligible else ReviewStatus.FAILED)
        if eligible:
            assert row.analysis_provenance['file_count'] == count
            assert row.analysis_provenance['finding_count'] == 0
        else:
            assert row.summary is None and row.analysis_provenance is None and not row.findings
    save(f'boundary-{size}-{count}.json', {'size_bytes': size if count <= 40 else None, 'files': count,
         'eligible': eligible, 'actual_status': row.status.value, 'provider_calls': len(state['ai_calls']),
         'elapsed_seconds': elapsed, 'timing_verdict': 'diagnostic only; no boundary timing SLO'})


@pytest.fixture
def infrastructure(tmp_path):
    if os.environ.get('REVIEWPILOT_PERFORMANCE') != '1':
        pytest.skip('BLOCKED: real PostgreSQL/Redis loads require REVIEWPILOT_PERFORMANCE=1 and disposable compose services')
    engine = create_engine(DB.replace('postgresql://', 'postgresql+psycopg://'), pool_pre_ping=True)
    broker = redis.Redis.from_url(BROKER, socket_connect_timeout=1, socket_timeout=1)
    try:
        with engine.connect() as connection:
            database_id = connection.scalar(text('SELECT system_identifier FROM pg_control_system()'))
        redis_id = broker.info('server')['run_id']
    except Exception:
        engine.dispose()
        pytest.skip('BLOCKED: dedicated loopback PostgreSQL/Redis unavailable (no deployment URL fallback)')
    # A familiar address or password alone does not identify a disposable service.
    try:
        expected_db = compose_output('exec', '-T', 'postgres', 'psql', '-U', 'test', '-d',
                                     'reviewpilot_test', '-Atc', 'SELECT system_identifier FROM pg_control_system()')
        redis_info = compose_output('exec', '-T', 'redis', 'redis-cli', 'INFO', 'server')
        assert str(database_id) == expected_db and f'run_id:{redis_id}' in redis_info.splitlines()
    except (OSError, subprocess.SubprocessError, AssertionError):
        engine.dispose()
        broker.close()
        pytest.fail('Loopback services must match the dedicated disposable Compose containers')
    environment = {k: v for k, v in os.environ.items() if k in {'PATH', 'LANG', 'LC_ALL', 'TMPDIR'}}
    environment.update(DATABASE_URL=DB, REDIS_URL=BROKER, PYTHON_DOTENV_DISABLED='1',
                       GITHUB_WEBHOOK_SECRET=SECRET, GITHUB_USER_TOKEN_KEY=USER_TOKEN_KEY.decode(), PYTHONPATH=str(HERE.parents[1]),
                       STAGE2_METRICS_DIR=str(tmp_path))
    # Only the fixed dedicated database is migrated/cleared. No user URL is accepted.
    subprocess.run([sys.executable, '-m', 'alembic', 'upgrade', 'head'], cwd=HERE.parents[1],
                   env=environment, check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    yield engine, broker, environment, tmp_path
    engine.dispose()
    broker.close()


def clean(engine, broker):
    with engine.begin() as connection:
        # Only this disposable, identity-checked database is reset. The
        # production migration must keep its append-only guard enabled.
        # Delivery receipts now survive review deletion and need an explicit test reset.
        connection.execute(text("ALTER TABLE finding_decisions DISABLE TRIGGER finding_decisions_append_only"))
        connection.execute(text(
            'TRUNCATE users, repositories, ai_quota_owners, '
            'github_installation_deliveries, github_removed_repositories, webhook_review_deliveries CASCADE'
        ))
        connection.execute(text("ALTER TABLE finding_decisions ENABLE TRIGGER finding_decisions_append_only"))
    broker.flushdb()  # Fixed disposable instance only.


def seed_jobs(engine, jobs=False):
    sessions = sessionmaker(engine, expire_on_commit=False)
    with sessions() as db:
        user = User(email='synthetic@example.com')
        credentials = Fernet(USER_TOKEN_KEY).encrypt(b'{"access_token":"synthetic-user-token"}').decode()
        connection = GitHubConnection(user=user, github_user_id=1, github_login='synthetic',
                                      installation_id=789, encrypted_user_credentials=credentials)
        repo = Repository(github_repository_id=10, name='project', owner_login='owner',
                          full_name='owner/project', github_url='https://github.com/owner/project')
        db.add(MonitoredRepository(user=user, repository=repo, github_connection=connection))
        reviews = []
        if jobs:
            for number in (range(1, 2) if jobs == 'warm' else range(1, 101)):
                pr = PullRequest(repository=repo, number=number, base_branch='main', head_branch='test',
                                 head_sha=SHA, github_url=f'https://github.com/owner/project/pull/{number}')
                row = Review(pull_request=pr, commit_sha=SHA)
                db.add(row)
                reviews.append(row)
        db.commit()
        return [(str(row.id), row.pull_request.number) for row in reviews]


def start_process(mode, environment, path):
    log = (path / f'{mode}.log').open('w')
    process = subprocess.Popen([sys.executable, str(HERE / 'bootstrap.py'), mode], cwd=HERE.parents[1],
                               env=environment, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    return process, log


def stop_process(process, log):
    process.terminate()
    try: process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
    log.close()


def sample_resources(process, engine, stop, observations):
    while not stop.wait(0.1):
        output = subprocess.run(['ps', '-axo', 'pid=,ppid=,rss=,pcpu='], capture_output=True, text=True).stdout
        rows = [line.split() for line in output.splitlines()]
        pids = {process.pid}
        for _ in range(3):
            pids.update(int(r[0]) for r in rows if len(r) == 4 and int(r[1]) in pids)
        samples = [r for r in rows if len(r) == 4 and int(r[0]) in pids]
        with engine.connect() as db:
            waiting = db.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname='reviewpilot_test' AND wait_event_type='Lock'"))
        observations.append({'time': time.time(), 'rss_kib': sum(int(r[2]) for r in samples),
                             'cpu_percent_ps': sum(float(r[3]) for r in samples), 'lock_waiting_sessions': waiting})


def process_metrics(path):
    rows = []
    for file in path.glob('process-*.jsonl'):
        rows.extend(json.loads(line) for line in file.read_text().splitlines())
    return rows


def instrumentation(rows, observations):
    return {'pool_acquisition_seconds': percentiles([r['seconds'] for r in rows if r['kind'] == 'pool']),
            'sql_execution_seconds': percentiles([r['seconds'] for r in rows if r['kind'] == 'sql']),
            'peak_rss_kib': max((r['rss_kib'] for r in observations), default=None),
            'peak_cpu_percent_ps': max((r['cpu_percent_ps'] for r in observations), default=None),
            'peak_lock_waiting_sessions': max((r['lock_waiting_sessions'] for r in observations), default=None),
            'lock_sampling_interval_seconds': 0.1,
            'configuration': [r for r in rows if r['kind'] == 'configuration']}


def send_webhook(client, number, delivery):
    payload = __import__('copy').deepcopy(PAYLOAD)
    payload['number'] = payload['pull_request']['number'] = number
    payload['pull_request']['html_url'] = f'https://github.com/owner/project/pull/{number}'
    body = json.dumps(payload).encode()
    headers = {'X-GitHub-Event': 'pull_request', 'X-GitHub-Delivery': delivery,
               'X-Hub-Signature-256': 'sha256=' + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()}
    start = time.perf_counter()
    response = client.post('/api/webhooks/github', content=body, headers=headers)
    return {'seconds': time.perf_counter() - start, 'code': response.status_code, 'body': response.json()}


@pytest.mark.performance
def test_pt001_webhook_burst(infrastructure):
    engine, broker, environment, path = infrastructure
    # This workload holds 100 unique jobs in one installation without a
    # worker. Exercise deduplication and outage recovery below the test cap.
    environment = dict(environment, REVIEW_PENDING_PER_INSTALLATION="125")
    results = []
    for repetition in range(3):
        clean(engine, broker)
        seed_jobs(engine)
        for file in path.glob('process-*.jsonl'): file.unlink()
        process, log = start_process('api', environment, path)
        observations, stop = [], threading.Event()
        sampler = threading.Thread(target=sample_resources, args=(process, engine, stop, observations))
        try:
            with httpx.Client(base_url='http://127.0.0.1:58000', timeout=10) as client:
                deadline = time.monotonic() + 20
                while True:
                    try:
                        if client.get('/health').status_code == 200: break
                    except httpx.HTTPError: pass
                    assert process.poll() is None and time.monotonic() < deadline, 'API did not start'
                    time.sleep(0.1)
                def send(number, delivery):
                    return send_webhook(client, number, delivery)
                for _ in range(20):
                    assert send(1001, 'warm').get('code') == 202
                clean(engine, broker)
                seed_jobs(engine)
                workload = [(n, f'{n}-{d // 2}') for n in range(1, 101) for d in range(5)]
                random.Random(repetition).shuffle(workload)
                record_start = time.time()
                sampler.start()
                start = time.perf_counter()
                with ThreadPoolExecutor(max_workers=20) as pool:
                    responses = list(pool.map(lambda pair: send(*pair), workload))
                duration = time.perf_counter() - start
                with sessionmaker(engine)() as db:
                    reviews = list(db.scalars(select(Review)))
                    assert len(reviews) == 100 and all(r.status == ReviewStatus.QUEUED for r in reviews)
                    assert len({(r.pull_request_id, r.commit_sha) for r in reviews}) == 100
                    assert all(r.pull_request.head_sha == SHA for r in reviews)
                rows = [r for r in process_metrics(path) if r['time'] >= record_start or r['kind'] == 'configuration']
                save(f'pt001-raw-{repetition + 1}.json', {'responses': responses, 'process_events': rows, 'resource_samples': observations})
                summary = {'repetition': repetition + 1, 'responses': responses, 'duration_seconds': duration,
                           'requests_per_second': 500 / duration, 'latency_seconds': percentiles([r['seconds'] for r in responses]),
                           'codes': dict(Counter(r['code'] for r in responses)),
                           'outcomes': dict(Counter(r['body'].get('reason', r['body'].get('status')) for r in responses)),
                           'review_rows': len(reviews), 'queue_messages': broker.llen('celery'),
                           **instrumentation(rows, observations)}
                results.append(summary)
                save('pt001.json', results)
                assert all(r['code'] == 202 for r in responses)
                assert broker.llen('celery') >= 100
                # Each fresh snapshot checks the installation and user grant;
                # duplicate deliveries need no GitHub I/O and intake never calls AI.
                assert sum(r['kind'] == 'github' for r in rows) == 2 * len(reviews)
                assert not any(r['kind'] == 'provider' for r in rows)
                assert summary['latency_seconds']['p95'] <= 1 and summary['latency_seconds']['p99'] <= 3
                # Real socket-level outage, separate from healthy-path percentiles.
                if repetition == 2:
                    compose_output('stop', 'redis')
                    try:
                        outage = [send(2000 + n, f'outage-{n}') for n in range(5)]
                        save('pt001-outage.json', outage)
                        assert all(r['code'] == 503 and 'secret' not in json.dumps(r['body']) for r in outage)
                        assert all(r['seconds'] <= 7 for r in outage)
                        with sessionmaker(engine)() as db:
                            assert len(list(db.scalars(select(Review)))) == 105
                            saved = {row.github_delivery_id: (str(row.id), row.retry_at) for row in db.scalars(
                                select(Review).where(Review.github_delivery_id.like('outage-%'),
                                                     Review.status == ReviewStatus.QUEUED))}
                        assert len(saved) == 5 and all(retry_at is not None for _, retry_at in saved.values())
                    finally:
                        compose_output('start', 'redis')
                    # Redis recovery does not bypass the durable REQ-007
                    # backoff. Redeliver the existing attempts when due.
                    next_due = max(retry_at for _, retry_at in saved.values())
                    deadline = time.monotonic() + 22
                    with engine.connect() as conn:
                        while conn.scalar(text('SELECT clock_timestamp()')) < next_due:
                            assert time.monotonic() < deadline, 'Dispatch retry did not become due'
                            time.sleep(0.1)
                    for n in range(5):
                        delivery = f'outage-{n}'
                        replay = send(2000 + n, delivery)
                        assert replay['code'] == 202 and replay['body']['review_id'] == saved[delivery][0]
                    assert broker.llen('celery') >= 5
        finally:
            stop.set()
            if sampler.ident: sampler.join(timeout=5)
            stop_process(process, log)
            (EVIDENCE / f'pt001-api-{repetition + 1}.log').write_text((path / 'api.log').read_text())


@pytest.mark.performance
def test_pt002_worker_load(infrastructure):
    engine, broker, environment, path = infrastructure
    # Match available prefork slots, leaving the separate contention tests to
    # verify admission denials. The warm-up runs on a clean ledger.
    environment = dict(environment, AI_REVIEW_MAX_CONCURRENT='4')
    from celery import Celery
    from app.celery_app import celery_settings
    # Avoid cached settings from earlier offline tests; publish to the fixed broker.
    celery_app = Celery('stage2-publisher', set_as_current=False)
    celery_app.conf.update(celery_settings(), broker_url=BROKER, result_backend=BROKER)
    def publish(identity):
        celery_app.send_task('app.reviews.tasks.review_pull_request', args=[identity])
    results = []
    for repetition in range(3):
        clean(engine, broker)
        warm_identity = seed_jobs(engine, jobs='warm')[0][0]
        for file in path.glob('process-*.jsonl'): file.unlink()
        process, log = start_process('worker', environment, path)
        observations, stop = [], threading.Event()
        sampler = threading.Thread(target=sample_resources, args=(process, engine, stop, observations))
        try:
            deadline = time.monotonic() + 30
            while not celery_app.control.ping(timeout=1):
                assert process.poll() is None and time.monotonic() < deadline, 'Worker did not start'
            publish(warm_identity)
            warm_deadline = time.monotonic() + 20
            while True:
                with sessionmaker(engine)() as db:
                    warm_row = db.get(Review, __import__('uuid').UUID(warm_identity))
                    if warm_row.status == ReviewStatus.COMPLETED: break
                    assert warm_row.status != ReviewStatus.FAILED
                assert time.monotonic() < warm_deadline, 'Warm-up review did not complete'
                time.sleep(0.1)
            clean(engine, broker)
            identities = seed_jobs(engine, jobs=True)
            record_start = time.time()
            sampler.start()
            enqueued = {}
            start = time.perf_counter()
            for identity, number in identities:
                enqueued[identity] = time.time()
                publish(identity)
                publish(identity)
            deadline = start + 120
            while True:
                with sessionmaker(engine)() as db:
                    reviews = list(db.scalars(select(Review)))
                    if all(r.status in {ReviewStatus.COMPLETED, ReviewStatus.FAILED} for r in reviews): break
                if time.perf_counter() > deadline: break
                time.sleep(0.1)
            # Wait for duplicate queue messages to be consumed too.
            drain_deadline = time.monotonic() + 10
            while broker.llen('celery') and time.monotonic() < drain_deadline: time.sleep(0.1)
            elapsed = time.perf_counter() - start
            rows = [r for r in process_metrics(path) if r['time'] >= record_start or r['kind'] == 'configuration']
            save(f'pt002-raw-{repetition + 1}.json', {'enqueued': enqueued, 'process_events': rows, 'resource_samples': observations})
            classes = {}
            with sessionmaker(engine)() as db:
                reviews = list(db.scalars(select(Review)))
                for name, numbers in [('small', range(1, 31)), ('medium', range(31, 71)), ('large', range(71, 101))]:
                    selected = [r for r in reviews if r.pull_request.number in numbers and r.completed_at and r.started_at]
                    classes[name] = {'completed': len(selected),
                        'running_to_completed_seconds': percentiles([(r.completed_at - r.started_at).total_seconds() for r in selected]),
                        'queue_to_start_seconds': percentiles([r.started_at.timestamp() - enqueued[str(r.id)] for r in selected]),
                        'enqueue_to_completion_seconds': percentiles([r.completed_at.timestamp() - enqueued[str(r.id)] for r in selected])}
                completed = [r.completed_at.timestamp() for r in reviews if r.completed_at]
                completion_seconds = max(completed) - min(enqueued.values()) if completed else None
                summary = {'repetition': repetition + 1, 'elapsed_including_duplicate_drain_seconds': elapsed,
                           'enqueue_to_last_completion_seconds': completion_seconds,
                           'jobs_per_second': 100 / completion_seconds if completion_seconds else None,
                           'status_counts': dict(Counter(r.status.value for r in reviews)), 'classes': classes,
                           'provider_calls': sum(r['kind'] == 'provider' for r in rows),
                           **instrumentation(rows, observations)}
                results.append(summary)
                save('pt002.json', results)
                assert all(r.status == ReviewStatus.COMPLETED for r in reviews) and len(reviews) == 100
                assert summary['provider_calls'] == 100
                hashes = Counter(r['context_sha256'] for r in rows if r['kind'] == 'provider')
                for row in reviews:
                    assert row.summary and row.commit_sha == SHA
                    expected = 0 if row.pull_request.number <= 70 else 30
                    assert len(row.findings) == row.analysis_provenance['finding_count'] == expected
                    assert row.analysis_provenance['context_sha256'] in hashes
                assert completion_seconds <= 120
                assert all(c['running_to_completed_seconds']['p95'] <= 5 for c in classes.values())
        finally:
            stop.set()
            if sampler.ident: sampler.join(timeout=5)
            stop_process(process, log)
            (EVIDENCE / f'pt002-worker-{repetition + 1}.log').write_text((path / 'worker.log').read_text())
