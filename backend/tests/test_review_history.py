"""REQ-008 integration with synthetic data and mocked GitHub authorization."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.models import FindingDecision, PullRequest, Repository, Review, ReviewFinding, ReviewStatus, ReviewVersion, User
from app.reviews import history, routes
from app.reviews.retry import stage_retry
from app.webhooks.schemas import PullRequestWebhook
from app.webhooks.service import ingest_pull_request
from test_github import HEADERS, context as github_context, settings
from test_monitored_repositories import context as monitored_context
from test_github_webhooks import PAYLOAD, context as webhook_context, intake_github, monitor, send
from test_review_inbox import context, seed
from test_review_tasks import valid_outcome
from test_sec004 import postgres_sessions

HEAD, BASE, OTHER = "a" * 40, "b" * 40, "c" * 40
SYNTHETIC_SECRET = "ghp_" + "S" * 36


def payload(head=HEAD, base=BASE, second=1):
    data = deepcopy(PAYLOAD)
    pr = data["pull_request"]
    pr["head"]["sha"] = head
    pr["base"]["sha"] = base
    pr["updated_at"] = f"2026-01-01T00:00:{second:02d}Z"
    return data


def post(client, review, finding, action, *, expected=0, rationale=None, request=None):
    return client.post(f"/api/reviews/{review}/findings/{finding}/disposition", headers=HEADERS, json={
        "action": action, "expected_revision": expected, "rationale": rationale, "request_id": str(request or uuid4()),
    })


def test_t001_t002_t003_t005_t007_new_versions_base_changes_and_stale_events(webhook_context):
    _, db = webhook_context
    monitor(db)
    first = send(webhook_context, payload(), delivery="first").json()
    second = send(webhook_context, payload(HEAD, OTHER, 3), delivery="second").json()
    assert first["status"] == second["status"] == "accepted"
    assert first["review_id"] != second["review_id"]
    assert send(webhook_context, payload(), delivery="first").json()["reason"] == "duplicate"
    assert send(webhook_context, payload("d" * 40, BASE, 2), delivery="stale").json()["reason"] == "snapshot_changed"
    previous = db.get(Review, UUID(first["review_id"]))
    current = db.get(Review, UUID(second["review_id"]))
    assert previous.version_id != current.version_id
    assert previous.status == current.status == ReviewStatus.QUEUED
    assert not db.get(ReviewVersion, previous.version_id).is_current
    assert db.get(ReviewVersion, current.version_id).is_current
    # A new delivery for a genuine force-push back selects the old version,
    # but does not create or pay for another attempt.
    replay = send(webhook_context, payload(HEAD, BASE, 4), delivery="force-push-back").json()
    assert replay["status"] == "ignored" and replay["review_id"] == first["review_id"]
    assert db.get(ReviewVersion, previous.version_id).is_current
    assert not db.get(ReviewVersion, current.version_id).is_current
    assert db.query(Review).count() == db.query(ReviewVersion).count() == 2


def test_t007_t008_ties_and_live_reconciliation_use_snapshot_not_arrival(webhook_context, monkeypatch):
    from app.webhooks import service
    _, db = webhook_context
    monitor(db)
    send(webhook_context, payload(), delivery="first")
    verified = []
    def live(owner, metadata, incoming):
        verified.append((owner, metadata.id))
        return incoming.head.sha == OTHER
    monkeypatch.setattr(service, "verify_webhook_snapshot", live)
    assert send(webhook_context, payload(OTHER), delivery="tie").json()["status"] == "accepted"
    assert send(webhook_context, payload(), delivery="delayed-tie").json()["reason"] == "duplicate"
    assert verified == [(789, 10), (789, 10)]
    incoming = PullRequestWebhook.model_validate(payload())
    assert ingest_pull_request(db, incoming, "stale-scan", reconciled=True,
                               verify_snapshot=lambda: False)["reason"] == "snapshot_changed"
    assert db.scalar(select(ReviewVersion).where(ReviewVersion.is_current)).head_sha == OTHER
    ingest_pull_request(db, incoming, "force-push-scan", reconciled=True, verify_snapshot=lambda: True)
    assert db.scalar(select(ReviewVersion).where(ReviewVersion.is_current)).head_sha == HEAD
    assert db.query(Review).count() == 2


def report_fixture(db, *, current=True):
    repo = db.scalar(select(Repository))
    pr = db.scalar(select(PullRequest))
    review = db.scalar(select(Review).where(Review.status == ReviewStatus.COMPLETED))
    version = ReviewVersion(pull_request_id=pr.id, head_sha=HEAD, base_sha=BASE, is_current=current)
    db.add(version)
    db.flush()
    review.version_id = version.id
    review.pinned_base_sha = BASE
    review.summary = f"Review of request. Synthetic token {SYNTHETIC_SECRET}."
    review.analysis_provenance = dict(valid_outcome().provenance.model_dump(mode="json"), finding_count=1)
    finding = new_finding(review)
    db.add(finding)
    db.commit()
    return repo, pr, review, finding, version


def new_finding(review):
    return ReviewFinding(review=review, category="Reliability", severity="High", file_path="app.py",
                         start_line=2, end_line=3, title="Unclear validation", explanation="The call may fail.",
                         recommended_action="Check the return value.", evidence="The result is read directly.",
                         impact="The request may stop.", confidence=0.9)


@pytest.fixture
def report(context):
    seed(context)
    return (*context, report_fixture(context[1]))


def test_t004_retry_attaches_to_same_snapshot_and_does_not_reset_attempt(report):
    client, db, responses, _, _, github, (_, pr, source, _, version) = report
    for attempt in db.scalars(select(Review)):
        attempt.status = ReviewStatus.FAILED
    db.commit()
    responses[("GET", "/repos/octocat/project/pulls/1")] = (200, {
        "number": 1, "state": "open", "merged": False, "head": {"sha": HEAD},
        "base": {"sha": BASE, "repo": {"id": 10}},
    })
    child, created = stage_retry(db, db.scalar(select(User.id)), source.id, lambda: github)
    db.commit()
    assert created and child.version_id == source.version_id == version.id
    assert source.status == ReviewStatus.FAILED and child.status == ReviewStatus.QUEUED
    assert db.query(ReviewVersion).count() == 1
    rows = client.get(f"/api/reviews/{child.id}/versions", headers=HEADERS).json()["reviews"]
    assert {row["id"] for row in rows} >= {str(child.id), str(source.id)}
    assert next(row for row in rows if row["id"] == str(child.id))["version"]["state"] == "current"
    assert pr.head_sha == HEAD


def test_t015_through_t024_history_filters_scope_cursor_and_metadata_only(report):
    client, db, _, _, _, _, (repo, pr, review, _, version) = report
    foreign = Repository(github_repository_id=11, name="private", owner_login="hidden", full_name="hidden/private",
                         github_url="https://github.com/hidden/private")
    other = PullRequest(repository=foreign, number=pr.number, title="Never show this title",
                        base_branch="main", head_branch="feat", head_sha=HEAD, github_url="https://example.invalid")
    db.add(Review(pull_request=other, commit_sha=HEAD, status=ReviewStatus.FAILED))
    db.add_all([Review(pull_request=pr, commit_sha=HEAD, status=ReviewStatus.QUEUED) for _ in range(3)])
    db.commit()

    def search(**params):
        result = client.get("/api/reviews", headers=HEADERS, params={"view": "history", **params})
        assert result.status_code == 200, result.text
        return result.json()

    matching = search(repository_id=str(repo.id), pr_number=1, status="Completed", version_state="current",
                      severity="High", category="Reliability", q="#1",
                      created_from="2020-01-01T00:00:00Z", created_to="2100-01-01T00:00:00Z")
    item, = matching["reviews"]
    assert item["id"] == str(review.id) and item["version"]["id"] == str(version.id)
    assert "summary" not in item and "findings" not in item
    assert matching["repositories"] == [{"id": str(repo.id), "name": "octocat/project"}]
    for params in ({"repository_id": str(foreign.id)}, {"q": "hidden"}, {"severity": "Low"},
                   {"version_state": "superseded"}, {"pr_number": 2}):
        assert search(**params)["reviews"] == []
    assert len(search(q="OCTOCAT")["reviews"]) == 8
    assert len(search(q=HEAD[:8])["reviews"]) == 8

    first = search(limit=2)
    db.add(Review(pull_request=pr, commit_sha=HEAD, created_at=datetime(2099, 1, 1, tzinfo=timezone.utc)))
    db.commit()
    ids = [row["id"] for row in first["reviews"]]
    cursor = first["next_cursor"]
    while cursor:
        page = search(limit=2, cursor=cursor)
        ids.extend(row["id"] for row in page["reviews"])
        cursor = page["next_cursor"]
    assert len(set(ids)) == len(ids) == 8
    for params in ({"cursor": "invalid"}, {"q": "x" * 101}, {"limit": 101}, {"pr_number": 0},
                   {"created_from": "2026-02-01T00:00:00Z", "created_to": "2026-01-01T00:00:00Z"}):
        assert client.get("/api/reviews", headers=HEADERS, params=params).status_code == 422


def test_finding_identity_matches_only_exact_evidence_within_snapshot(report):
    client, db, _, _, _, _, (_, pr, review, finding, version) = report
    def fingerprint(attempt):
        result = client.get(f"/api/reviews/{attempt.id}", headers=HEADERS).json()
        return result["findings"][0]["logical_finding_id"]
    fingerprint0 = fingerprint(review)
    assert fingerprint0 and len(fingerprint0) == 64
    new_version = ReviewVersion(pull_request_id=pr.id, head_sha=HEAD, base_sha=OTHER)
    db.add(new_version)
    db.flush()
    for target in (version, new_version):
        attempt = Review(pull_request=pr, commit_sha=HEAD, pinned_base_sha=target.base_sha,
                         version_id=target.id, status=ReviewStatus.COMPLETED, summary="Review",
                         analysis_provenance=dict(review.analysis_provenance, base_sha=target.base_sha))
        cloned = new_finding(attempt)
        db.add_all([attempt, cloned])
        db.commit()
        assert (fingerprint(attempt) == fingerprint0) is (target.id == version.id)
        if target.id == version.id:
            assert post(client, review.id, finding.id, "acknowledge").status_code == 200
            state = client.get(f"/api/reviews/{attempt.id}", headers=HEADERS).json()["findings"][0]
            assert state["disposition"] == "open"
            cloned.evidence = "Different evidence despite the same title and location."
            db.commit()
            assert fingerprint(attempt) != fingerprint0


def test_t025_through_t035_append_only_workflow_validation_replay_and_evidence(report):
    client, db, _, _, _, _, (_, _, review, finding, _) = report
    path = f"/api/reviews/{review.id}/findings/{finding.id}"
    before = (finding.title, finding.evidence, finding.confidence)
    for text_value in (None, "", "  ", "short", "x" * 1001):
        assert post(client, review.id, finding.id, "dismiss", rationale=text_value).status_code == 422
    assert db.query(FindingDecision).count() == 0

    key = uuid4()
    initial = post(client, review.id, finding.id, "acknowledge", request=key).json()
    assert initial["actor_id"] == str(db.scalar(select(User.id)))
    assert initial["previous"] == "open" and initial["disposition"] == "acknowledged"
    assert post(client, review.id, finding.id, "acknowledge", request=key).json() == initial
    assert post(client, review.id, finding.id, "dismiss", request=key, rationale="Different valid reason.").status_code == 409
    assert post(client, review.id, finding.id, "dismiss", rationale="A conflicting update.").status_code == 409
    assert post(client, review.id, finding.id, "resolve", expected=1, rationale="A future fix is verified.").status_code == 409
    escalation = post(client, review.id, finding.id, "escalate", expected=1,
                      rationale=f"Consult the owner. {SYNTHETIC_SECRET}").json()
    assert escalation["disposition"] == "escalated" and "[REDACTED:" in escalation["rationale"]
    assert post(client, review.id, finding.id, "resolve", expected=2, rationale="Maintainer verified the fix.").json()["disposition"] == "resolved"
    assert post(client, review.id, finding.id, "reopen", expected=3).json()["disposition"] == "open"
    assert post(client, review.id, finding.id, "dismiss", expected=4, rationale="The library handles this case.").json()["disposition"] == "dismissed"

    response = client.get(f"{path}/history", headers=HEADERS)
    assert SYNTHETIC_SECRET not in response.text
    page = response.json()
    assert page["revision"] == 5 and page["disposition"] == "dismissed"
    assert [event["action"] for event in page["events"]] == ["dismiss", "reopen", "resolve", "escalate", "acknowledge"]
    assert all(event["created_at"] and event["actor_id"] == initial["actor_id"] for event in page["events"])
    db.refresh(finding)
    assert (finding.title, finding.evidence, finding.confidence) == before
    selected = client.get(f"/api/reviews/{review.id}", headers=HEADERS).json()["findings"][0]
    assert selected["disposition"] == "dismissed" and selected["decision_revision"] == 5
    invalid = client.post(f"{path}/disposition", headers=HEADERS, json={
        "action": "dismiss", "expected_revision": 5, "request_id": str(uuid4()), "actor_id": SYNTHETIC_SECRET,
    })
    assert invalid.status_code == 422 and SYNTHETIC_SECRET not in invalid.text


def test_t032_failed_insert_does_not_change_disposition(report):
    client, db, _, _, _, _, (_, _, review, finding, _) = report
    db.execute(text("CREATE TRIGGER fail_decision BEFORE INSERT ON finding_decisions "
                    "BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END"))
    db.commit()
    assert post(client, review.id, finding.id, "acknowledge").status_code == 503
    db.rollback()
    assert db.query(FindingDecision).count() == 0
    data = client.get(f"/api/reviews/{review.id}", headers=HEADERS).json()
    assert data["findings"][0]["disposition"] == "open"


def test_t036_through_t043_historical_export_size_privacy_and_live_revocation(report, monkeypatch):
    client, db, responses, _, provider, _, (repo, pr, review, finding, version) = report
    version.is_current = False
    db.flush()
    new = ReviewVersion(pull_request_id=pr.id, head_sha=OTHER, base_sha=BASE, is_current=True)
    db.add(new)
    review.validation_report = {"raw_diagnostic": "must not export"}
    review.recovery = {"internal_diagnostic": "must not export"}
    db.commit()
    post(client, review.id, finding.id, "escalate", rationale=f"Ask the owner. {SYNTHETIC_SECRET}")
    path = f"/api/reviews/{review.id}"
    export = client.get(f"{path}/export", headers=HEADERS)
    assert export.status_code == 200 and export.headers["Content-Type"] == "application/json"
    assert export.headers["Cache-Control"] == "private, no-store"
    assert export.headers["Content-Disposition"] == f'attachment; filename="review-{review.id}.json"'
    data = export.json()
    assert data["commit_sha"] == HEAD and data["version"]["state"] == "superseded"
    assert data["findings"][0]["decision_history"][0]["disposition"] == "escalated"
    assert SYNTHETIC_SECRET not in export.text and "must not export" not in export.text
    assert "recovery" not in data and "validation" not in data

    with monkeypatch.context() as patch:
        patch.setattr(routes, "MAX_EXPORT_BYTES", 1)
        assert client.get(f"{path}/export", headers=HEADERS).status_code == 413
        patch.setattr(routes, "MAX_EXPORT_EVENTS", 0)
        assert client.get(f"{path}/export", headers=HEADERS).status_code == 413

    def check_denied():
        for suffix in ("", "/versions", "/export", f"/findings/{finding.id}/history"):
            reply = client.get(path + suffix, headers=HEADERS)
            assert reply.status_code == 404 and "octocat" not in reply.text
        assert post(client, review.id, finding.id, "dismiss", expected=1,
                    rationale="I no longer have access.").status_code == 404
        assert client.get("/api/reviews", params={"view": "history", "repository_id": str(repo.id)},
                          headers=HEADERS).json()["reviews"] == []

    provider.subject = "other-user"
    check_denied()
    provider.subject = "local-1"
    responses[("GET", "/user/installations/789/repositories")] = (200, {"total_count": 0, "repositories": []})
    check_denied()


def test_t006_t008_t033_postgres_version_and_decision_races(postgres_sessions, intake_github):
    with postgres_sessions() as db:
        monitor(db)
        user = db.scalar(select(User.id))
    barrier = Barrier(2)
    def ingest(reconciled):
        with postgres_sessions() as db:
            barrier.wait(timeout=10)
            return ingest_pull_request(db, PullRequestWebhook.model_validate(payload()),
                                       "reconciled" if reconciled else "webhook",
                                       reconciled=reconciled, verify_snapshot=lambda: True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(ingest, (False, True)))
    assert sorted(result["status"] for result in results) == ["accepted", "ignored"]

    with postgres_sessions() as db:
        row, = db.scalars(select(Review))
        assert db.query(ReviewVersion).count() == 1
        assert db.get(ReviewVersion, row.version_id).is_current
        db.add(other_user := User(email="reviewer-two@example.com"))
        finding = new_finding(row)
        db.add(finding)
        db.commit()
        identity, actors = finding.id, (user, other_user.id)

    def decide(args):
        actor, action = args
        with postgres_sessions() as db:
            finding = db.get(ReviewFinding, identity)
            request = history.DecisionRequest(action=action, expected_revision=0, request_id=uuid4(),
                                              rationale="Concurrent reviewer decision.")
            barrier.wait(timeout=10)
            try:
                event = history.append_decision(db, finding, actor, request)
                db.commit()
                return event.revision
            except HTTPException as exc:
                return exc.status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(decide, zip(actors, ("acknowledge", "escalate")))) == [1, 409]
    with postgres_sessions() as db:
        event, = db.scalars(select(FindingDecision))
        assert event.revision == 1 and event.actor_id in actors


def test_t063_postgres_migration_backfills_verified_snapshots_and_fences_history():
    import os
    from pathlib import Path
    import subprocess
    import sys
    from sqlalchemy import create_engine
    from sqlalchemy.exc import DBAPIError

    if os.getenv("REVIEWPILOT_SECURITY_POSTGRES") != "1":
        pytest.skip("Requires opt-in disposable PostgreSQL")
    schema = "req008_" + uuid4().hex
    url = "postgresql+psycopg://test:test@127.0.0.1:55432/reviewpilot_test"
    admin = create_engine(url)
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    with admin.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    directory = Path(__file__).resolve().parents[1]
    env = dict(os.environ, DATABASE_URL=url, PGOPTIONS=f"-c search_path={schema}", PYTHON_DOTENV_DISABLED="1")

    def migrate(direction, target):
        result = subprocess.run([sys.executable, "-m", "alembic", direction, target], cwd=directory,
                                env=env, capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stderr

    ids = {key: uuid4() for key in ("user", "repo", "pr", "parent", "child", "unknown", "connection", "finding", "event", "request")}
    try:
        migrate("upgrade", "0012")
        with engine.begin() as conn:
            for statement in (
                "INSERT INTO users (id,email) VALUES (:user,'reviewer@example.test')",
                "INSERT INTO github_connections (id,user_id,github_user_id,github_login) VALUES (:connection,:user,11,'member')",
                "INSERT INTO repositories (id,github_repository_id,owner_login,name,full_name,github_url)"
                " VALUES (:repo,10,'owner','project','owner/project','https://example.test')",
                "INSERT INTO pull_requests (id,repository_id,number,base_branch,head_branch,head_sha,github_url)"
                " VALUES (:pr,:repo,1,'main','feature',repeat('a',40),'https://example.test/pull/1')",
                "INSERT INTO reviews (id,pull_request_id,commit_sha,status,github_delivery_id,pinned_base_sha,created_at)"
                " VALUES (:parent,:pr,repeat('a',40),'Failed','legacy-delivery',repeat('b',40),'2025-01-01'),"
                " (:unknown,:pr,repeat('c',40),'Completed',NULL,NULL,'2025-02-01')",
                "INSERT INTO reviews (id,pull_request_id,commit_sha,status,retry_of_review_id,retry_connection_id,"
                " base_commit_sha,quota_installation_id) VALUES (:child,:pr,repeat('a',40),'Partial',:parent,:connection,repeat('b',40),789)",
                "INSERT INTO review_findings (id,review_id,category,severity,title,explanation,recommended_action,evidence,impact)"
                " VALUES (:finding,:child,'Correctness','Low','Title','Explanation','Action','Evidence','Impact')",
            ):
                conn.execute(text(statement), ids)
        migrate("upgrade", "0013")
        with engine.begin() as conn:
            assert conn.execute(text("SELECT id, head_sha, base_sha, is_current FROM review_versions")).one() == (
                ids["parent"], HEAD, BASE, True)
            rows = dict(conn.execute(text("SELECT id,version_id FROM reviews")).all())
            assert rows == {ids["parent"]: ids["parent"], ids["child"]: ids["parent"], ids["unknown"]: None}
            assert conn.execute(text("SELECT status,retry_of_review_id FROM reviews WHERE id=:child"), ids).one() == (
                "Partial", ids["parent"])
            assert conn.execute(text("SELECT evidence,impact FROM review_findings WHERE id=:finding"), ids).one() == (
                "Evidence", "Impact")
            conn.execute(text("""INSERT INTO finding_decisions
                (id,review_id,finding_id,actor_id,revision,request_id,action,previous,disposition)
                VALUES (:event,:child,:finding,:user,1,:request,'acknowledge','open','acknowledged')"""), ids)
        for statement in ("UPDATE finding_decisions SET rationale='changed'", "DELETE FROM finding_decisions",
                          "TRUNCATE finding_decisions"):
            with pytest.raises(DBAPIError, match="append-only"), engine.begin() as conn:
                conn.execute(text(statement))
        migrate("downgrade", "0012")
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM reviews")) == 3
            assert conn.scalar(text("SELECT count(*) FROM review_findings")) == 1
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


def test_t011_t012_t013_t014_unchanged_diff_anchor_matches_only_the_same_pr(report):
    from types import SimpleNamespace

    client, db, _, _, _, _, (_, pr, review, finding, version) = report
    finding.source_anchor = "d" * 64
    next_version = ReviewVersion(pull_request_id=pr.id, head_sha=OTHER, base_sha=BASE)
    db.add(next_version)
    db.flush()
    next_review = Review(pull_request=pr, commit_sha=OTHER, pinned_base_sha=BASE, version_id=next_version.id,
                         status=ReviewStatus.COMPLETED, summary="Review",
                         analysis_provenance=dict(review.analysis_provenance, commit_sha=OTHER))
    other_finding = new_finding(next_review)
    other_finding.source_anchor = finding.source_anchor
    db.add_all([next_review, other_finding])
    db.commit()

    def detail(attempt):
        return client.get(f"/api/reviews/{attempt.id}", headers=HEADERS).json()["findings"]

    original, = detail(review)
    matched, = detail(next_review)
    assert matched["identity_scope"] == original["identity_scope"] == "unchanged_diff"
    assert matched["logical_finding_id"] == original["logical_finding_id"]
    assert post(client, review.id, finding.id, "acknowledge").status_code == 200
    assert detail(next_review)[0]["disposition"] == "open"
    different_repository_attempt = SimpleNamespace(pull_request_id=uuid4(), version_id=uuid4())
    provenance = routes.verified_provenance(review)
    unrelated, _ = history.finding_identity(different_repository_attempt, finding, provenance, finding.source_anchor)
    assert unrelated != original["logical_finding_id"]

    duplicate = new_finding(next_review)
    duplicate.source_anchor = other_finding.source_anchor
    next_review.analysis_provenance = dict(next_review.analysis_provenance, finding_count=2)
    db.add(duplicate)
    db.commit()
    assert [item["logical_finding_id"] for item in detail(next_review)] == [None, None]
    assert all(item["identity_scope"] == "unmatched" for item in detail(next_review))


def test_t021_bounded_history_endpoint_sample(report, record_property):
    from statistics import median
    from time import perf_counter

    client, db, _, _, _, _, (_, pr, review, finding, _) = report
    db.add_all([Review(pull_request=pr, commit_sha=HEAD, status=ReviewStatus.QUEUED) for _ in range(200)])
    db.commit()
    path = f"/api/reviews/{review.id}"
    results = {operation: [] for operation in ("history", "versions", "disposition", "export")}

    def sample(operation, request):
        before = perf_counter()
        response = request()
        results[operation].append((perf_counter() - before) * 1000)
        assert response.status_code == 200, response.text
        return response.json()

    for revision in range(10):
        page = sample("history", lambda: client.get("/api/reviews?view=history&limit=20", headers=HEADERS))
        assert len(page["reviews"]) == 20 and page["next_cursor"]
        page = sample("versions", lambda: client.get(f"{path}/versions", headers=HEADERS))
        assert len(page["reviews"]) == 20 and page["next_cursor"]
        sample("disposition", lambda: post(client, review.id, finding.id, "reopen" if revision % 2 else "dismiss",
                                           expected=revision, rationale="Reviewed this call site."))
        sample("export", lambda: client.get(f"{path}/export", headers=HEADERS))
    record_property("req008_sqlite_testclient_median_ms",
                    ", ".join(f"{operation}={median(samples):.2f}" for operation, samples in results.items()))
