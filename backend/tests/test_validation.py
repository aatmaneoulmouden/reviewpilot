"""REQ-006 tests with synthetic snapshots and a recording executor. No tools run."""

import base64
from dataclasses import replace
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from alembic.migration import MigrationContext
from alembic.operations import Operations
import httpx
import pytest
from sqlalchemy import create_engine, select, text

from app.models import AuditEvent, Review, ReviewStatus
from app.reviews import tasks
from app.reviews.results import ReviewProcessingError
from app.validation import executor
from app.validation.contracts import SnapshotIdentity
from app.validation.executor import ExecutorUnavailable, Reply
from app.validation.policy import LIMITS
from app.validation.service import assess, run_validation
from app.validation.snapshot import SnapshotUnavailable, prepare_snapshot
from test_review_processing import BASE, SHA, pipeline
from test_review_tasks import context
from test_github import settings

SOURCE = b"import yaml\nparsed = yaml.load(input())\nprint(missing)\n"
BLOB = hashlib.sha1(f"blob {len(SOURCE)}\0".encode() + SOURCE, usedforsecurity=False).hexdigest()
TREE = "e" * 40
ENTRY = {"path": "app.py", "mode": "100644", "type": "blob", "sha": BLOB, "size": len(SOURCE)}
FAKE_SECRET = "ghp_" + "aB1234567890" * 3


def payload(tool, line=None, path="/workspace/input/app.py"):
    if tool == "ruff":
        return [{"code": "F821", "filename": path, "location": {"row": line or 3},
                 "message": FAKE_SECRET, "url": "javascript:alert(1)"}]
    return {"errors": [], "results": [{"test_id": "B506", "filename": path, "line_number": line or 2,
                                       "issue_severity": "MEDIUM", "code": SOURCE.decode(),
                                       "issue_text": FAKE_SECRET}]}


class RecordingExecutor:
    profile = "synthetic-fixture-v1"

    def __init__(self, mutate=None):
        self.jobs = []
        self.mutate = mutate

    def execute(self, job):
        self.jobs.append(job)
        reply = Reply(job.id, job.snapshot.identity, job.tool.id, job.tool.version, "completed",
                      exit_code=1, output=json.dumps(payload(job.tool.id)).encode())
        return self.mutate(job, reply) if self.mutate else reply


@pytest.fixture
def inputs():
    identity = SnapshotIdentity(review_id=uuid4(), repository_id=10, commit_sha=SHA, base_sha=BASE)
    source = Mock()
    source.snapshot_tree_sha.return_value = TREE
    source.snapshot_tree.return_value = [ENTRY.copy()]
    source.snapshot_blob.return_value = SOURCE
    authorize = Mock(return_value=("octocat/project", FAKE_SECRET))
    return identity, source, authorize


def run(inputs, paths=None, *, enabled=True):
    identity, source, authorize = inputs
    return run_validation(identity, source, {"app.py"} if paths is None else paths, authorize, enabled=enabled)


def finding(**changes):
    return SimpleNamespace(**({"title": "Unsafe YAML loader", "category": "Security", "file_path": "app.py",
                              "start_line": 2, "end_line": 2, "confidence": 0.91} | changes))


@pytest.mark.parametrize("enabled,status", [(False, "disabled"), (True, "unavailable")])
def test_no_executor_never_stages_or_runs(inputs, enabled, status):
    assert run(inputs, enabled=enabled).status == status
    _, source, authorize = inputs
    assert not source.mock_calls and not authorize.mock_calls


def test_disabled_never_resolves_executor(inputs, monkeypatch):
    admission = Mock(side_effect=AssertionError)
    monkeypatch.setattr(executor, "approved_executor", admission)
    assert run(inputs, enabled=False).status == "disabled"
    admission.assert_not_called()


def test_only_pinned_tool_plans_and_immutable_snapshot(inputs, monkeypatch):
    boundary = RecordingExecutor()
    monkeypatch.setattr(executor, "approved_executor", lambda: boundary)
    result = run(inputs, {"app.py", "pyproject.toml", ".bandit", "package.json"})
    assert result.status == "completed"
    assert [(job.tool.id, job.tool.version) for job in boundary.jobs] == [
        ("ruff", "0.11.13"), ("bandit", "1.7.9")]
    assert all(job.limits == LIMITS and job.targets == ("/workspace/input/app.py",)
               and FAKE_SECRET not in repr(job) for job in boundary.jobs)
    assert "--isolated" in boundary.jobs[0].tool.arguments
    assert "--ignore-nosec" in boundary.jobs[1].tool.arguments
    _, source, authorize = inputs
    assert source.snapshot_tree_sha.call_args.args[2] == SHA
    assert source.snapshot_blob.call_args.args[2:4] == (BLOB, len(SOURCE))
    assert authorize.call_count == 3
    assert all(run.completed_at >= run.started_at and run.executor_profile == boundary.profile
               for run in result.runs)
    assert result.snapshot.repository_id == 10 and result.snapshot.base_sha == BASE
    serialized = result.model_dump_json()
    assert FAKE_SECRET not in serialized and "javascript:" not in serialized and "yaml.load(input())" not in serialized
    target = finding()
    verdict = assess(result, target)
    assert target.confidence == 0.91
    assert verdict.status == "validated" and verdict.supporting_ids == [result.runs[1].diagnostics[0].id]
    assert assess(result, finding(title="Undefined name", category="Correctness",
                                 start_line=3, end_line=3)).status == "validated"
    for change in (dict(file_path="other.py"), dict(start_line=1), dict(end_line=3)):
        assert assess(result, finding(**change)).reason == "no_matching_evidence"
    assert assess(result, finding(title="Unrelated security warning")).status == "not_applicable"


def test_unsupported_language_does_not_read_or_run(inputs, monkeypatch):
    boundary = RecordingExecutor()
    monkeypatch.setattr(executor, "approved_executor", lambda: boundary)
    result = run(inputs, {"package.json", "app.ts"})
    assert result.status == "not_applicable" and not boundary.jobs
    assert not inputs[1].mock_calls
    assert assess(result, finding(file_path="app.ts")).status == "not_applicable"


@pytest.mark.parametrize("path", ["../bad.py", "/bad.py", "-cmd.py", ".git/a.py", "bad\\b.py",
                                  "https:bad.py", "x/../../bad.py", "a/\u202eb.py"])
def test_unsafe_stage_paths_are_rejected(inputs, path):
    identity, source, _ = inputs
    with pytest.raises(SnapshotUnavailable):
        prepare_snapshot(source, FAKE_SECRET, "octocat/project", identity, {path})
    assert not source.mock_calls


@pytest.mark.parametrize("entry", [{"mode": "120000"}, {"mode": "100755"}, {"type": "commit"},
                                   {"size": LIMITS.max_file_bytes + 1}, {"sha": "../unexpected"}])
def test_unsafe_tree_entries_never_download(inputs, entry):
    identity, source, _ = inputs
    source.snapshot_tree.return_value = [ENTRY | entry]
    with pytest.raises(SnapshotUnavailable):
        prepare_snapshot(source, FAKE_SECRET, "octocat/project", identity, {"app.py"})
    source.snapshot_blob.assert_not_called()


@pytest.mark.parametrize("mode,run_status,reason", [
    ("cross_repo", "failed", "tool_failed"), ("wrong_version", "failed", "tool_failed"),
    ("wrong_id", "failed", "tool_failed"), ("bad_json", "failed", "tool_failed"),
    ("outside_path", "failed", "tool_failed"), ("bad_line", "failed", "tool_failed"),
    ("wrong_rule", "failed", "tool_failed"), ("scan_error", "failed", "tool_failed"),
    ("too_large", "completed", "incomplete_output"), ("timeout", "timed_out", "tool_timed_out"),
    ("unavailable", "unavailable", "tool_unavailable"), ("clean", "completed", "no_matching_evidence"),
])
def test_incomplete_or_empty_results_do_not_validate(inputs, monkeypatch, mode, run_status, reason):
    def mutate(job, reply):
        if job.tool.id != "bandit":
            return reply
        if mode == "cross_repo":
            return replace(reply, snapshot=reply.snapshot.model_copy(update={"repository_id": 11}))
        if mode == "wrong_version":
            return replace(reply, version="9.9.9")
        if mode == "wrong_id":
            return replace(reply, job_id=uuid4())
        if mode == "bad_json":
            return replace(reply, output=b"{")
        if mode == "too_large":
            return replace(reply, output=b" " * (LIMITS.output_bytes + 1))
        if mode == "timeout":
            return replace(reply, status="timed_out", exit_code=None)
        if mode == "unavailable":
            raise ExecutorUnavailable()
        data = payload("bandit")
        if mode == "clean":
            return replace(reply, exit_code=0, output=b'{"errors":[],"results":[]}')
        if mode == "outside_path":
            data["results"][0]["filename"] = "/etc/app.py"
        if mode == "bad_line":
            data["results"][0]["line_number"] = 999
        if mode == "wrong_rule":
            data["results"][0]["test_id"] = "B102"
        if mode == "scan_error":
            data["errors"] = ["private"]
        return replace(reply, output=json.dumps(data).encode())

    monkeypatch.setattr(executor, "approved_executor", lambda: RecordingExecutor(mutate))
    result = run(inputs)
    assert result.status == ("completed" if mode == "clean" else "incomplete")
    assert result.runs[1].status == run_status
    assert not result.runs[1].diagnostics
    verdict = assess(result, finding())
    assert (verdict.status, verdict.reason) == ("unvalidated", reason)
    assert verdict.supporting_ids == verdict.contradictory_ids == []


def test_duplicate_diagnostic_count_is_stable(inputs, monkeypatch):
    def duplicate(job, reply):
        data = payload(job.tool.id)
        if job.tool.id == "ruff":
            return replace(reply, output=json.dumps(data * 5).encode())
        return reply

    monkeypatch.setattr(executor, "approved_executor", lambda: RecordingExecutor(duplicate))
    result = run(inputs)
    assert len(result.runs[0].diagnostics) == 1 and not result.runs[0].truncated


def test_revocation_before_dispatch_prevents_content_egress(inputs, monkeypatch):
    boundary = RecordingExecutor()
    monkeypatch.setattr(executor, "approved_executor", lambda: boundary)
    inputs[2].side_effect = [("octocat/project", FAKE_SECRET), ReviewProcessingError("authorization")]
    with pytest.raises(ReviewProcessingError, match="Reconnect"):
        run(inputs)
    assert not boundary.jobs


def attach_snapshot_handler(state):
    def snapshot_handler(request):
        path = request.url.path
        if "/git/commits/" in path:
            assert path.endswith(SHA)
            return httpx.Response(200, json={"sha": SHA, "tree": {"sha": TREE}})
        if "/git/trees/" in path:
            assert path.endswith(TREE)
            return httpx.Response(200, json={"sha": TREE, "truncated": False, "tree": [ENTRY]})
        assert path.endswith(BLOB)
        return httpx.Response(200, json={"sha": BLOB, "size": len(SOURCE), "encoding": "base64",
                                         "content": base64.b64encode(SOURCE).decode()})
    state["snapshot_handler"] = snapshot_handler


@pytest.mark.parametrize("mode", ["success", "timed_out", "no_executor"])
def test_worker_preserves_ai_and_persists_evidence_without_replay(pipeline, monkeypatch, mode):
    sessions, identity, state = pipeline
    state["output"]["findings"][0].update(vars(finding()))
    state["comparison"]["files"][0]["patch"] = "@@ -2 +2 @@\n-old = None\n+parsed = yaml.load(input())"
    attach_snapshot_handler(state)
    monkeypatch.setenv("REVIEW_VALIDATION_ENABLED", "true")

    def reply_for_review(job, reply):
        if job.tool.id == "bandit":
            if mode == "timed_out":
                return replace(reply, status="timed_out", exit_code=None)
            return reply
        return reply

    boundary = RecordingExecutor(reply_for_review)
    if mode == "no_executor":
        monkeypatch.setenv("REVIEW_RETRY_MAX_PER_STAGE", "0")
    if mode != "no_executor":
        monkeypatch.setattr(executor, "approved_executor", lambda: boundary)
    tasks.review_pull_request.run(str(identity))
    tasks.review_pull_request.run(str(identity))
    assert len(state["ai_calls"]) == 1
    assert len(boundary.jobs) == (0 if mode == "no_executor" else 2)
    with sessions() as db:
        review = db.get(Review, identity)
        assert review.status == (ReviewStatus.COMPLETED if mode == "success" else ReviewStatus.PARTIAL)
        saved, = review.findings
        assert saved.confidence == 0.91
        report = review.validation_report
        assessment = report["assessments"][str(saved.id)]
        assert report["snapshot"]["commit_sha"] == SHA != review.pull_request.head_sha
        assert assessment["status"] == ("validated" if mode == "success" else "unvalidated")
        if mode == "success":
            assert assessment["supporting_ids"] == [report["runs"][1]["diagnostics"][0]["id"]]
        if mode == "timed_out":
            assert assessment["reason"] == "tool_timed_out"
        if mode == "no_executor":
            assert assessment["reason"] == "executor_unavailable" and not report["runs"]
        assert FAKE_SECRET not in json.dumps(report)


def test_migration_keeps_existing_rows_on_upgrade_and_downgrade():
    # Load the project revision as a file; the installed Alembic package owns its namespace.
    import runpy
    from pathlib import Path

    revision = runpy.run_path(str(Path(__file__).parents[1] / "alembic/versions/0011_validation_report.py"))
    with create_engine("sqlite://").begin() as db:
        db.execute(text("CREATE TABLE reviews (id INTEGER PRIMARY KEY, summary TEXT NOT NULL)"))
        db.execute(text("INSERT INTO reviews VALUES (1, 'Historical review')"))
        with Operations.context(MigrationContext.configure(db)):
            revision["upgrade"]()
            assert db.execute(text("SELECT summary, validation_report FROM reviews")).one() == (
                "Historical review", None)
            revision["downgrade"]()
        assert db.execute(text("SELECT * FROM reviews")).one() == (1, "Historical review")


def test_manual_retry_runs_normal_validation_path_once(pipeline, monkeypatch):
    from test_manual_retry import worker_retry

    sessions, parent_id, child_id, state = worker_retry(pipeline)
    attach_snapshot_handler(state)
    monkeypatch.setenv("REVIEW_VALIDATION_ENABLED", "true")
    boundary = RecordingExecutor()
    monkeypatch.setattr(executor, "approved_executor", lambda: boundary)
    for _ in range(2):
        tasks.review_pull_request.run(str(child_id))
    assert len(boundary.jobs) == 2 and len(state["ai_calls"]) == 1
    assert all(job.snapshot.identity.review_id == child_id for job in boundary.jobs)
    with sessions() as db:
        parent, child = db.get(Review, parent_id), db.get(Review, child_id)
        assert parent.status == ReviewStatus.FAILED and parent.validation_report is None
        assert child.status == ReviewStatus.COMPLETED and child.retry_of_review_id == parent_id
        assert child.validation_report["snapshot"]["base_sha"] == child.base_commit_sha == BASE
        events = db.scalars(select(AuditEvent).where(AuditEvent.target_id == child.id)).all()
        assert sorted((event.tool, event.action) for event in events) == [
            ("bandit", "tool_completed"), ("bandit", "tool_started"),
            ("ruff", "tool_completed"), ("ruff", "tool_started"),
        ]


def test_governance_tool_audit_pairs_include_only_safe_codes(inputs, monkeypatch):
    boundary = RecordingExecutor(lambda job, reply: replace(reply, status="timed_out", exit_code=None)
                                 if job.tool.id == "ruff" else reply)
    monkeypatch.setattr(executor, "approved_executor", lambda: boundary)
    identity, source, authorize = inputs
    events = []
    result = run_validation(identity, source, {"app.py"}, authorize, enabled=True,
                            audit=lambda tool, correlation, status: events.append((tool, correlation, status)))
    assert result.status == "incomplete"
    assert [(tool, status) for tool, _, status in events] == [
        ("ruff", None), ("ruff", "timed_out"), ("bandit", None), ("bandit", "completed"),
    ]
    assert events[0][1] == events[1][1] and events[2][1] == events[3][1] and events[0][1] != events[2][1]
    assert FAKE_SECRET not in repr(events)
