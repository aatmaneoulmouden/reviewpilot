"""REQ-003 checks using the verified disposable Compose services."""
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
import os
import signal
import subprocess
import sys
import time
from uuid import UUID, uuid4

from celery import Celery
import httpx
import pytest
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.celery_app import celery_settings
from app.github.access import active_connections
from app.models import AIQuotaOwner, AIReviewAttempt, ConnectionStatus, GitHubConnection, Review, ReviewStatus
from app.reviews.quotas import reserve_invocation
from app.webhooks.schemas import InstallationChange
from app.webhooks.service import apply_installation_change
from test_performance import (
    BROKER, DB, HERE, clean, infrastructure, percentiles, process_metrics, save, seed_jobs,
    send_webhook, start_process, stop_process,
)

pytestmark = pytest.mark.performance


def test_legacy_upgrade_and_downgrade(infrastructure):
    """T011/T025. Preserve historical rows and validate the migrated constraints."""
    admin, _, environment, _ = infrastructure
    schema = 'req003_' + uuid4().hex
    with admin.begin() as db:
        db.execute(text(f'CREATE SCHEMA {schema}'))
    environment = dict(environment, PGOPTIONS=f'-c search_path={schema}')
    engine = create_engine(DB.replace('postgresql://', 'postgresql+psycopg://'),
                           connect_args={'options': f'-c search_path={schema}'})

    def migrate(direction, revision):
        subprocess.run([sys.executable, '-m', 'alembic', direction, revision], cwd=HERE.parents[1],
                       env=environment, check=True, timeout=30, capture_output=True)

    try:
        migrate('upgrade', '0006')
        ids = {name: uuid4() for name in ('user', 'connection', 'repo', 'selection', 'pr', 'completed',
                                        'failed', 'historical', 'finding')}
        with engine.begin() as db:
            statements = [
                "INSERT INTO users (id,email,auth_provider,auth_subject) VALUES (:user,'legacy@example.test','issuer','subject')",
                """INSERT INTO github_connections (id,user_id,github_user_id,github_login,installation_id,status)
                   VALUES (:connection,:user,11,'synthetic',789,'Disconnected')""",
                """INSERT INTO repositories (id,github_repository_id,owner_login,name,full_name,github_url,is_private)
                   VALUES (:repo,10,'owner','project','owner/project','https://example.test',true)""",
                """INSERT INTO monitored_repositories (id,user_id,repository_id,github_connection_id,is_active)
                   VALUES (:selection,:user,:repo,:connection,false)""",
                """INSERT INTO pull_requests (id,repository_id,number,base_branch,head_branch,head_sha,github_url)
                   VALUES (:pr,:repo,1,'main','feature',repeat('b',40),'https://example.test/pull/1')""",
                """INSERT INTO reviews (id,pull_request_id,commit_sha,status,github_delivery_id,analysis_provenance,error_code)
                   VALUES (:completed,:pr,repeat('a',40),'Completed','legacy-delivery',
                           jsonb_build_object('commit_sha', repeat('a',40)),NULL),
                          (:failed,:pr,repeat('b',40),'Failed','failed-delivery',NULL,'github'),
                          (:historical,:pr,repeat('a',40),'Completed',NULL,NULL,NULL)""",
                """INSERT INTO review_findings (id,review_id,category,severity,title,explanation,recommended_action)
                   VALUES (:finding,:completed,'Correctness','Low','Legacy title','Legacy explanation','Legacy action')""",
            ]
            for statement in statements:
                db.execute(text(statement), ids)

        def snapshot():
            with engine.connect() as db:
                return [
                    db.execute(text(query)).all()
                    for query in (
                        'SELECT id,auth_provider,auth_subject FROM users',
                        'SELECT id,user_id,installation_id,status FROM github_connections',
                        'SELECT id,user_id,repository_id,github_connection_id,is_active FROM monitored_repositories',
                        'SELECT id,repository_id,head_sha FROM pull_requests',
                        'SELECT id,pull_request_id,commit_sha,status,github_delivery_id,analysis_provenance,error_code '
                        'FROM reviews ORDER BY id',
                        'SELECT id,review_id,title FROM review_findings',
                    )
                ]

        before = snapshot()
        migrate('upgrade', '0007')
        with engine.begin() as db:
            db.execute(text('INSERT INTO github_removed_repositories VALUES (789,10)'))
        migrate('upgrade', '0008')
        assert snapshot() == before
        with engine.connect() as db:
            assert db.scalar(text('SELECT version_num FROM alembic_version')) == '0008'
            assert db.scalar(text('SELECT encrypted_user_credentials IS NULL FROM github_connections'))
            assert db.execute(text('SELECT installation_id,repository_id FROM github_removed_repositories')).one() == (789, 10)
            assert db.scalar(text('SELECT count(*) FROM ai_review_attempts')) == 0
            assert db.scalar(text('SELECT bool_and(quota_installation_id IS NULL AND dispatch_after IS NULL) FROM reviews'))
            assert dict(db.execute(text('SELECT id,review_id FROM webhook_review_deliveries')).all()) == {
                'legacy-delivery': ids['completed'], 'failed-delivery': ids['failed'],
            }
            catalog = inspect(db)
            assert {i['name'] for i in catalog.get_indexes('ai_review_attempts')} >= {
                'ix_ai_attempt_owner_time', 'ix_ai_attempt_owner_lease',
            }
            assert catalog.get_pk_constraint('ai_review_attempts')['constrained_columns'] == ['review_id']
            assert {fk['referred_table'] for fk in catalog.get_foreign_keys('ai_review_attempts')} == {
                'reviews', 'ai_quota_owners',
            }
        with pytest.raises(IntegrityError) as violation, engine.begin() as db:
            db.execute(text("""
                INSERT INTO reviews (id,pull_request_id,commit_sha,github_delivery_id)
                VALUES (:historical,:pr,repeat('a',40),'another-delivery')
                ON CONFLICT (id) DO UPDATE SET github_delivery_id=excluded.github_delivery_id
            """), ids)
        assert violation.value.orig.diag.constraint_name == 'uq_review_webhook_pr_commit'
        assert snapshot() == before
        migrate('upgrade', '0009')
        assert snapshot() == before
        with engine.begin() as db:
            assert db.scalar(text('SELECT bool_and(retry_of_review_id IS NULL AND retry_connection_id IS NULL '
                                  'AND base_commit_sha IS NULL) FROM reviews'))
            db.execute(text("""
                INSERT INTO reviews (id,pull_request_id,commit_sha,base_commit_sha,retry_of_review_id,
                                     retry_connection_id,quota_installation_id)
                VALUES (:id,:pr,repeat('b',40),repeat('c',40),:failed,:connection,789)
            """), dict(ids, id=uuid4()))
        with pytest.raises(IntegrityError) as violation, engine.begin() as db:
            db.execute(text("""
                INSERT INTO reviews (id,pull_request_id,commit_sha,base_commit_sha,retry_of_review_id,
                                     retry_connection_id,quota_installation_id)
                VALUES (:id,:pr,repeat('d',40),repeat('c',40),:failed,:connection,789)
            """), dict(ids, id=uuid4()))
        assert violation.value.orig.diag.constraint_name == 'uq_review_retry_parent'
        migrate('upgrade', '0010')
        with engine.begin() as db:
            assert db.scalar(text('SELECT version_num FROM alembic_version')) == '0010'
            assert db.execute(text('SELECT evidence,impact FROM review_findings WHERE id=:finding'), ids).one() == (None, None)
            assert db.scalar(text('SELECT retry_of_review_id FROM reviews WHERE retry_of_review_id=:failed'), ids) == ids['failed']
            db.execute(text("UPDATE review_findings SET evidence='Synthetic evidence', impact='Synthetic impact' WHERE id=:finding"), ids)
            assert db.execute(text('SELECT evidence,impact FROM review_findings WHERE id=:finding'), ids).one() == (
                'Synthetic evidence', 'Synthetic impact',
            )
        migrate('downgrade', '0009')
        assert not {'evidence', 'impact'} & {column['name'] for column in inspect(engine).get_columns('review_findings')}
        # Downgrade preserves review rows, but necessarily drops the added lineage.
        migrate('downgrade', '0008')
        with engine.begin() as db:
            assert db.scalar(text('SELECT count(*) FROM reviews')) == 4
            db.execute(text('DELETE FROM reviews WHERE id NOT IN (:completed,:failed,:historical)'), ids)
        assert snapshot() == before
        migrate('downgrade', '0007')
        assert snapshot() == before
        assert 'ai_review_attempts' not in inspect(engine).get_table_names()
        migrate('upgrade', '0008')
        assert snapshot() == before
    finally:
        engine.dispose()
        with admin.begin() as db:
            db.execute(text(f'DROP SCHEMA {schema} CASCADE'))


def test_reservation_transaction_rolls_back(infrastructure, monkeypatch):
    """T004. A PostgreSQL constraint failure rolls back an in-flight reservation."""
    engine, broker, _, _ = infrastructure
    clean(engine, broker)
    identity = UUID(seed_jobs(engine, jobs='warm')[0][0])
    sessions = sessionmaker(engine)
    monkeypatch.setenv('AI_REVIEW_QUOTA_LIMIT', '1')
    with sessions.begin() as db:
        db.get(Review, identity).status = ReviewStatus.RUNNING
    with sessions() as db:
        def fail_commit(session):
            session.flush()
            session.execute(text('INSERT INTO ai_quota_owners (installation_id) VALUES (789)'))

        event.listen(db, 'before_commit', fail_commit, once=True)
        with pytest.raises(IntegrityError) as violation:
            reserve_invocation(db, db.get(Review, identity), 789)
        assert violation.value.orig.sqlstate == '23505'
        db.rollback()
    with sessions() as db:
        assert db.get(Review, identity).quota_installation_id is None
        assert db.get(AIReviewAttempt, identity) is None
        reserve_invocation(db, db.get(Review, identity), 789)
    with sessions() as db:
        assert db.get(AIReviewAttempt, identity).installation_id == 789
        assert db.get(AIQuotaOwner, 789) is not None


def wait_for(predicate, timeout, message):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.1)
    pytest.fail(message)


def test_committed_revocation_before_pre_ai_check(infrastructure):
    """T003/T023. Commit deletion while a real worker is retrieving synthetic context."""
    engine, broker, environment, path = infrastructure
    clean(engine, broker)
    sessions = sessionmaker(engine)
    identity = UUID(seed_jobs(engine, jobs='warm')[0][0])
    gate = path / 'hold-comparison'
    gate.touch()
    publisher = Celery('req003-publisher', set_as_current=False)
    publisher.conf.update(celery_settings(), broker_url=BROKER, result_backend=BROKER)
    worker, log = start_process('worker', environment, path)
    try:
        publisher.send_task('app.reviews.tasks.review_pull_request', args=[str(identity)])
        wait_for(lambda: any(row['kind'] == 'comparison' for row in process_metrics(path)),
                 20, 'Worker did not reach comparison retrieval')
        with sessions() as earlier:
            connection = earlier.scalar(select(GitHubConnection))
            assert connection.status == ConnectionStatus.CONNECTED
            with sessions() as revoke:
                payload = InstallationChange.model_validate({'action': 'deleted', 'installation': {'id': 789}})
                assert apply_installation_change(revoke, 'deleted', payload, 'req003-deletion')['status'] == 'accepted'
            assert active_connections(earlier) == []
            earlier.refresh(connection)
            assert connection.status == ConnectionStatus.DISCONNECTED
            assert connection.encrypted_user_credentials is None
        gate.unlink()

        def failed():
            with sessions() as db:
                return db.get(Review, identity).status == ReviewStatus.FAILED

        wait_for(failed, 10, 'Revoked review did not fail closed')
        with sessions() as db:
            review = db.get(Review, identity)
            assert review.error_code == 'authorization'
            assert review.analysis_provenance is None
            assert db.get(AIReviewAttempt, identity) is None
        assert not any(row['kind'] == 'provider' for row in process_metrics(path))
        output = (path / 'worker.log').read_text()
        assert f'review_id={identity} error_category=authorization' in output
        assert 'synthetic-user-token' not in output and 'x = 1 / divisor' not in output
    finally:
        gate.unlink(missing_ok=True)
        stop_process(worker, log)
        publisher.close()


def test_prefork_restart_and_beat_recovery(infrastructure):
    """T005/T006/T008–T010. Terminate only the synthetic worker process group."""
    engine, broker, environment, path = infrastructure
    clean(engine, broker)
    sessions = sessionmaker(engine)
    publisher = Celery('req003-publisher', set_as_current=False)
    publisher.conf.update(celery_settings(), broker_url=BROKER, result_backend=BROKER)
    identity, _ = seed_jobs(engine, jobs='warm')[0]
    identity = UUID(identity)
    gate = path / 'hold-provider'
    gate.touch()

    def publish(review_id):
        publisher.send_task('app.reviews.tasks.review_pull_request', args=[str(review_id)])

    def review_status(review_id):
        with sessions() as db:
            return db.get(Review, review_id).status

    def calls():
        return [row for row in process_metrics(path) if row['kind'] == 'provider']

    environment = dict(environment, AI_REVIEW_MAX_CONCURRENT='1')
    worker, log = start_process('worker', environment, path)
    try:
        publish(identity)
        wait_for(lambda: calls(), 20, 'Worker did not reach the synthetic provider')
        assert review_status(identity) == ReviewStatus.RUNNING
        with sessions() as db:
            assert db.get(AIReviewAttempt, identity).released_at is None
        os.killpg(worker.pid, signal.SIGKILL)
        worker.wait(timeout=10)
        stopped = time.monotonic()
    finally:
        stop_process(worker, log)
        gate.unlink(missing_ok=True)

    # Advance only the synthetic row ages to exercise the production thresholds.
    # The replacement worker and Beat retain the production schedule and task limits.
    with sessions.begin() as db:
        original = db.get(Review, identity)
        original.started_at = datetime.now(timezone.utc) - timedelta(seconds=901)
        db.get(AIReviewAttempt, identity).expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        waiting = Review(pull_request_id=original.pull_request_id, commit_sha=original.commit_sha)
        db.add(waiting)
        db.flush()
        waiting_id = waiting.id

    # Queued delivery before a worker exists, then duplicate delivery after restart.
    publish(identity)
    worker, log = start_process('worker', environment, path)
    beat = beat_log = None
    try:
        beat, beat_log = start_process('beat', environment, path)
        wait_for(lambda: review_status(waiting_id) == ReviewStatus.COMPLETED, 85,
                 'Beat did not dispatch the queued review to the replacement worker')
        assert review_status(identity) == ReviewStatus.FAILED
        with sessions() as db:
            assert db.get(Review, identity).error_code == 'abandoned'
            assert db.get(Review, identity).analysis_provenance is None
            assert db.get(AIReviewAttempt, identity).released_at is None
            assert db.get(AIReviewAttempt, waiting_id).released_at is not None
        assert len(calls()) == 2
        assert 'recover-review-dispatch' in (path / 'beat.log').read_text()
        save('req003-restart.json', {'recovery_seconds': time.monotonic() - stopped,
                                     'provider_calls': len(calls()), 'beat_interval_seconds': 60})
    finally:
        if beat is not None:
            stop_process(beat, beat_log)
        stop_process(worker, log)
        publisher.close()


def test_signed_webhook_to_worker_latency(infrastructure):
    """T016–T018. Measure paired ingress, claim and terminal timestamps."""
    engine, broker, environment, path = infrastructure
    # Keep the 60-job latency sample independent of admission backpressure.
    environment = dict(environment, REVIEW_PENDING_PER_INSTALLATION="75")
    clean(engine, broker)
    sessions = sessionmaker(engine)
    seed_jobs(engine)
    api, api_log = start_process('api', environment, path)
    worker = worker_log = None
    try:
        worker, worker_log = start_process('worker', dict(environment, AI_REVIEW_MAX_CONCURRENT='4'), path)
        with httpx.Client(base_url='http://127.0.0.1:58000', timeout=10) as client:
            def healthy():
                try:
                    return client.get('/health').status_code == 200
                except httpx.ConnectError:
                    return False

            wait_for(healthy, 15, 'API did not become healthy')
            warm = send_webhook(client, 1, 'req003-warm')
            assert warm['body']['status'] == 'accepted'

            def terminal(identities):
                with sessions() as db:
                    rows = list(db.scalars(select(Review).where(Review.id.in_(identities))))
                    if len(rows) == len(identities) and all(row.completed_at for row in rows):
                        return rows

            wait_for(lambda: terminal([UUID(warm['body']['review_id'])]), 20, 'Worker did not finish warm-up')

            def submit(number):
                sent = datetime.now(timezone.utc)
                response = send_webhook(client, number, f'req003-{number}')
                assert response['code'] == 202 and response['body']['status'] == 'accepted'
                return UUID(response['body']['review_id']), (sent, response['seconds'])

            bands = {'small': range(2, 22), 'medium': range(31, 51), 'large': range(71, 91)}
            numbers = [n for triplet in zip(*bands.values()) for n in triplet]
            with ThreadPoolExecutor(max_workers=12) as pool:
                ingress = dict(pool.map(submit, numbers))
            wait_for(lambda: terminal(ingress), 45, 'Synthetic webhook reviews did not reach terminal state')
            results = {}
            with sessions() as db:
                rows = list(db.scalars(select(Review).where(Review.id.in_(ingress))))
                for band, members in bands.items():
                    group = [r for r in rows if r.pull_request.number in members]
                    results[band] = {
                        'samples': len(group),
                        'failures': sum(r.status == ReviewStatus.FAILED for r in group),
                        'ack_seconds': percentiles([ingress[r.id][1] for r in group]),
                        'queue_seconds': percentiles([(r.started_at - r.created_at).total_seconds() for r in group]),
                        'startup_seconds': percentiles([(r.started_at - ingress[r.id][0]).total_seconds() for r in group]),
                        'completion_seconds': percentiles([(r.completed_at - r.created_at).total_seconds() for r in group]),
                        'processing_seconds': percentiles([(r.completed_at - r.started_at).total_seconds() for r in group]),
                    }
            save('req003-ingress-to-completion.json', results)
            assert all(result['samples'] == 20 and result['failures'] == 0 for result in results.values())
    finally:
        if worker is not None:
            stop_process(worker, worker_log)
        stop_process(api, api_log)
