"""Optional validation stage; independent of paid model execution and review status."""

from datetime import datetime, timezone
import logging
import re
from time import monotonic
from uuid import uuid4, uuid5

from app.github.service import GitHubError
from app.security.screening import ScreeningError, screen_model
from app.validation import executor
from app.validation.adapters import normalize
from app.validation.contracts import FindingAssessment, SnapshotIdentity, ToolRun, ValidationExecution, ValidationReport
from app.validation.executor import ExecutorUnavailable, Job
from app.validation.policy import LIMITS, TOOLS
from app.validation.snapshot import SnapshotUnavailable, prepare_snapshot, stageable_path

logger = logging.getLogger(__name__)


def run_validation(identity: SnapshotIdentity, source, changed_paths, authorize, *, enabled: bool, audit=None) -> ValidationExecution:
    stage_started = monotonic()

    def result(status, reason, **kwargs):
        execution = ValidationExecution(snapshot=identity, status=status, reason=reason, **kwargs)
        logger.info("Validation stage review_id=%s status=%s reason=%s tools=%s failed=%s timed_out=%s elapsed_ms=%s",
                    identity.review_id, status, reason, len(execution.runs),
                    sum(run.status == "failed" for run in execution.runs),
                    sum(run.status == "timed_out" for run in execution.runs),
                    int((monotonic() - stage_started) * 1000))
        return execution

    if not enabled:
        return result("disabled", "disabled")
    boundary = executor.approved_executor()
    profile = getattr(boundary, "profile", None)
    if not isinstance(profile, str) or not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,63}", profile):
        return result("unavailable", "executor_unavailable")
    name, token = authorize()
    start = monotonic()
    try:
        snapshot = prepare_snapshot(source, token, name, identity, changed_paths)
    except (GitHubError, SnapshotUnavailable, ScreeningError):
        return result("unavailable", "snapshot_unavailable", preparation_ms=int((monotonic() - start) * 1000))
    finally:
        del token
    preparation_ms = int((monotonic() - start) * 1000)
    if not snapshot.files:
        return result("not_applicable", "outside_coverage", preparation_ms=preparation_ms)

    runs = []
    for tool in TOOLS.values():
        authorize()  # Revocation must propagate, including between tools.
        job = Job(uuid5(identity.review_id, f"python-validation-v1:{tool.id}"), tool, snapshot, LIMITS)
        correlation = uuid4()
        if audit is not None:
            audit(tool.id, correlation, None)
        started_at = datetime.now(timezone.utc)
        parsing_ms = None
        status, exit_code, truncated, diagnostics = "unavailable", None, False, []
        try:
            reply = boundary.execute(job)
            completed_at = datetime.now(timezone.utc)
            if (reply.job_id, reply.snapshot, reply.tool, reply.version) != (
                    job.id, identity, tool.id, tool.version):
                raise ValueError("Mismatched executor reply")
            if (reply.status not in ("completed", "failed", "timed_out", "unavailable")
                    or type(reply.truncated) is not bool or type(reply.output) is not bytes
                    or (reply.exit_code is not None and (
                        type(reply.exit_code) is not int or not 0 <= reply.exit_code <= 255))):
                raise ValueError("Invalid executor reply")
            status, exit_code = reply.status, reply.exit_code
            truncated = reply.truncated or len(reply.output) > LIMITS.output_bytes
            if status == "completed":
                if exit_code not in (0, 1):
                    raise ValueError("Invalid tool exit code")
                if not truncated:
                    parsing_started = monotonic()
                    try:
                        diagnostics, truncated = normalize(job, reply)
                    finally:
                        parsing_ms = int((monotonic() - parsing_started) * 1000)
        except ExecutorUnavailable:
            completed_at = datetime.now(timezone.utc)
        except (ValueError, TypeError, AttributeError, RecursionError, TimeoutError):
            # A client timeout does not establish termination of an isolated job.
            status, exit_code, truncated, diagnostics = "failed", None, False, []
            completed_at = datetime.now(timezone.utc)
        except Exception:
            if audit is not None:
                audit(tool.id, correlation, "failed")
            raise
        run = ToolRun(id=job.id, tool=tool.id, version=tool.version, configuration="python-changed-v1",
                      executor_profile=profile, status=status, exit_code=exit_code,
                      started_at=started_at, completed_at=completed_at, truncated=truncated, parsing_ms=parsing_ms,
                      diagnostics=diagnostics)
        try:
            safe = screen_model(run)
            if safe != run:
                raise ScreeningError()
        except ScreeningError:
            run = run.model_copy(update={"status": "failed", "exit_code": None, "diagnostics": []})
        if audit is not None:
            audit(tool.id, correlation, "incomplete" if run.status == "completed" and run.truncated else run.status)
        runs.append(run)
    complete = all(run.status == "completed" and not run.truncated for run in runs)
    return result("completed" if complete else "incomplete", "tools_completed" if complete else "tool_incomplete",
                  preparation_ms=preparation_ms, runs=runs)


def assess(execution: ValidationExecution, finding) -> FindingAssessment:
    if execution.status in {"disabled", "unavailable"}:
        return FindingAssessment(status="unvalidated", reason=execution.reason)
    title = " ".join(finding.title.casefold().split())
    tools = [tool for tool in TOOLS.values()
             if execution.status != "not_applicable" and stageable_path(finding.file_path or "")
             and tool.category == finding.category and tool.finding_title == title]
    if not tools:
        return FindingAssessment(status="not_applicable", reason="outside_coverage")
    tool = tools[0]
    options = {"applicable_tools": [tool.id]}
    run = next((run for run in execution.runs if run.tool == tool.id), None)
    if run is None or run.status != "completed":
        reason = {"failed": "tool_failed", "timed_out": "tool_timed_out"}.get(
            run.status if run else None, "tool_unavailable")
        return FindingAssessment(status="unvalidated", reason=reason, **options)
    matches = [entry.id for entry in run.diagnostics if entry.rule == tool.rule
               and entry.path == finding.file_path and entry.line == finding.start_line == finding.end_line]
    if matches:
        return FindingAssessment(status="validated", reason="matching_rule", supporting_ids=matches, **options)
    return FindingAssessment(status="unvalidated",
                             reason="incomplete_output" if run.truncated else "no_matching_evidence", **options)


def evidence_integrity(execution: ValidationExecution) -> bool:
    """Check identity and rule ownership after a report crosses the storage boundary."""
    seen = set()
    for run in execution.runs:
        tool = TOOLS[run.tool]
        if (run.id != uuid5(execution.snapshot.review_id, f"{execution.policy}:{run.tool}")
                or run.version != tool.version):
            return False
        for entry in run.diagnostics:
            if (entry.id in seen or entry.rule != tool.rule or entry.message != tool.message
                    or not stageable_path(entry.path)
                    or entry.id != uuid5(run.id, f"{entry.rule}:{entry.line}:{entry.path}")):
                return False
            seen.add(entry.id)
    return True


def build_report(execution: ValidationExecution, findings) -> ValidationReport:
    started = monotonic()
    assessments = {finding.id: assess(execution, finding) for finding in findings}
    return ValidationReport(**execution.model_dump(), assessments=assessments,
                            correlation_ms=int((monotonic() - started) * 1000))
