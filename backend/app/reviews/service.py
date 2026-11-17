"""Worker-only retrieval, AI analysis and validation. The task owns persistence."""

import hashlib
import json
import logging
import re
from time import monotonic

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.config import get_github_settings, get_repository_context_settings, get_review_ai_settings, review_validation_enabled
from app.github.access import accessible_repositories, active_connections, user_token
from app.github.service import GitHubError, GitHubService
from app.models import Review
from app.repositories.policy import evaluate, subscriptions
from app.reviews.provider import prompt_version, request_review
from app.reviews.quotas import reserve_invocation, release_invocation
from app.reviews.references import valid_path
from app.reviews.repository_context import retrieve_repository_context
from app.reviews.results import (
    FINDING_SCHEMA_VERSION, ProcessingOutcome, ReviewOutput, ReviewOutputV2, ReviewProcessingError, ReviewProvenance,
)

from app.security.screening import Screening, ScreeningError
from app.validation.contracts import SnapshotIdentity
from app.validation.service import run_validation
from app.reviews.recovery import TransientReviewError

MAX_CONTEXT_BYTES = 80_000
logger = logging.getLogger(__name__)


def patch_lines(patch: str, additions: int, deletions: int) -> set[int]:
    """Validate full unified hunks and return supported new-side line references.

    Checking hunk lengths and API change counts rejects truncated text patches.
    Removed files are analyzed but cannot receive a new-side line finding.
    """
    lines: set[int] = set()
    old_remaining = new_remaining = added = removed = 0
    new_line = 0
    saw_hunk = False
    for line in patch.splitlines():
        header = re.fullmatch(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@.*", line)
        if header:
            if old_remaining or new_remaining:
                raise ReviewProcessingError("context")
            old_remaining = int(header[2] or 1)
            new_remaining = int(header[4] or 1)
            new_line = int(header[3])
            saw_hunk = True
        elif line.startswith("\\ No newline at end of file"):
            continue
        elif saw_hunk and line.startswith((" ", "+", "-")):
            if line[0] in {" ", "-"}:
                old_remaining -= 1
            if line[0] in {" ", "+"}:
                new_remaining -= 1
                lines.add(new_line)
                new_line += 1
            added += line[0] == "+"
            removed += line[0] == "-"
            if old_remaining < 0 or new_remaining < 0:
                raise ReviewProcessingError("context")
        else:
            raise ReviewProcessingError("context")
    if not saw_hunk or old_remaining or new_remaining or added != additions or removed != deletions:
        raise ReviewProcessingError("context")
    return lines


def build_context(pr: dict, comparison: dict, commit_sha: str) -> tuple[str, dict[str, set[int]]]:
    locations = {}
    files = []
    try:
        for item in comparison["files"]:
            path, patch = item["filename"], item["patch"]
            if (not isinstance(path, str) or not valid_path(path)
                    or path in locations or not isinstance(patch, str) or not patch
                    or len(patch.encode()) > MAX_CONTEXT_BYTES
                    or type(item["additions"]) is not int or type(item["deletions"]) is not int
                    or item["additions"] < 0 or item["deletions"] < 0):
                raise ReviewProcessingError("context")
            lines = patch_lines(patch, item["additions"], item["deletions"])
            locations[path] = set() if item["status"] == "removed" else lines
            files.append({"path": path, "status": item["status"], "patch": patch})
        if not 1 <= len(files) <= 40:
            raise ReviewProcessingError("context")
        title, body = pr.get("title") or "", pr.get("body") or ""
        if not isinstance(title, str) or not isinstance(body, str) or len(title) > 1000 or len(body) > 8000:
            raise ReviewProcessingError("context")
        context = json.dumps({"commit_sha": commit_sha, "base_sha": pr["base"]["sha"],
                              "title": title, "description": body, "files": files}, ensure_ascii=False)
        if len(context.encode()) > MAX_CONTEXT_BYTES:
            raise ReviewProcessingError("context")
        return context, locations
    except (KeyError, TypeError, ValueError):
        raise ReviewProcessingError("context") from None


def diff_finding_anchors(comparison, findings):
    """Hash approved immutable file evidence without retaining file contents."""
    paths = {finding.file_path for finding in findings}
    anchors = {}
    for item in comparison["files"]:
        path, blob = item["filename"], item.get("sha")
        if path not in paths or not isinstance(blob, str) or not re.fullmatch(r"[0-9a-f]{40}", blob):
            continue
        if item["status"] not in {"modified", "added"}:
            continue
        try:
            patch = Screening().text(item["patch"])
        except ScreeningError:
            continue
        if not patch.detected:
            data = json.dumps([blob, item["status"], patch.text], ensure_ascii=False, separators=(",", ":"))
            anchors[path] = hashlib.sha256(data.encode()).hexdigest()
    return anchors


def validate_review_locations(output: ReviewOutput, commit_sha: str,
                              locations: dict[str, set[int]]) -> None:
    if output.commit_sha != commit_sha:
        raise ReviewProcessingError("output")
    for finding in output.findings:
        supported = locations.get(finding.file_path, set())
        if not all(line in supported for line in range(finding.start_line, finding.end_line + 1)):
            raise ReviewProcessingError("output")


def retryable_github(exc):
    return (exc.health == "rate_limit" and exc.retry_after is not None
            or exc.status_code == 503 and exc.health in {"unavailable", "context_timeout"})


def grant_checker(db, github, review):
    pr = review.pull_request
    repo = pr.repository
    github_id = repo.github_repository_id
    repository_id = repo.id

    language_cache = {}

    def verify_grant(expected=None, *, enforce_policy=False, base_sha=None):
        transient = None
        excluded = False
        connections = active_connections(db, repository_id=repository_id)
        policies = subscriptions(db, repository_id, connections)
        if expected is not None and enforce_policy:
            connections.sort(key=lambda connection: connection.id != expected[0])
        for connection in connections:
            if review.retry_connection_id is not None and connection.id != review.retry_connection_id:
                continue
            if review.quota_installation_id not in (None, connection.installation_id):
                continue
            grant = (connection.id, connection.installation_id)
            if expected is not None and expected != grant and (
                    not enforce_policy or expected[1] != connection.installation_id):
                continue
            if connection.id not in policies:
                continue
            try:
                token = user_token(db, github, connection)
                verified = accessible_repositories(db, github, connection, {github_id}, token)
            except GitHubError as exc:
                if retryable_github(exc):
                    transient = exc
                continue
            if github_id in verified and (review.retry_connection_id is None or
                                          not (verified[github_id].archived or verified[github_id].disabled)):
                name = verified[github_id].full_name
                if enforce_policy:
                    try:
                        reason, _ = evaluate(
                            policies[connection.id], github, token, name, github_id, pr.number,
                            expected=(review.commit_sha, base_sha or review.base_commit_sha or review.pinned_base_sha),
                            cache=language_cache,
                        )
                    except GitHubError as exc:
                        if retryable_github(exc):
                            transient = exc
                        excluded = True
                        continue
                    if reason is not None:
                        excluded = True
                        continue
                return grant, name, token
        # Persist any refresh rotation before ending this attempt.
        db.commit()
        if transient is not None:
            raise TransientReviewError("authorization", transient.retry_after) from None
        raise ReviewProcessingError("monitoring_policy" if excluded else "authorization")

    return verify_grant


def get_diff(github, token, name, review, *, observe_base=None):
    pr = review.pull_request
    pinned = review.base_commit_sha or review.pinned_base_sha
    try:
        return github.review_context(
            token, name, pr.repository.github_repository_id, pr.number, review.commit_sha,
            pinned_base=pinned, observe_base=observe_base,
            require_open=review.retry_of_review_id is not None or review.reconciliation_source,
        )
    except GitHubError as exc:
        if retryable_github(exc):
            raise TransientReviewError("github", exc.retry_after) from None
        code = ("context" if exc.health == "context_limit" else "authorization"
                if exc.health in {"forbidden", "disconnected", "invalid_credentials"} else "github")
        raise ReviewProcessingError(code) from None


def validation_audit(db):
    callback = db.info.get("review_validation_audit")
    return {"audit": callback} if callback else {}


def resume_validation(db, review):
    """Reload only the validation inputs, using the paid report's immutable base."""
    github = GitHubService(get_github_settings())
    verify = grant_checker(db, github, review)
    grant, name, token = verify()
    db.commit()
    metadata, comparison = get_diff(github, token, name, review)
    provenance = ReviewProvenance.model_validate_json(json.dumps(review.analysis_provenance))
    if metadata["base"]["sha"] != provenance.base_sha:
        raise ReviewProcessingError("snapshot")
    _, locations = build_context(metadata, comparison, review.commit_sha)

    def authorize():
        _, name, token = verify(grant)
        return name, token

    identity = SnapshotIdentity(review_id=review.id,
                                repository_id=review.pull_request.repository.github_repository_id,
                                commit_sha=review.commit_sha, base_sha=provenance.base_sha)
    validation = run_validation(identity, github, {path for path, lines in locations.items() if lines},
                                authorize, enabled=True, **validation_audit(db))
    verify(grant)
    return validation


def process_pull_request_review(db: Session, review: Review) -> ProcessingOutcome:
    try:
        ai = get_review_ai_settings()
        context_settings = get_repository_context_settings()
        github = GitHubService(get_github_settings())
    except (ValueError, GitHubError):
        raise ReviewProcessingError("configuration") from None
    advance = db.info.get("review_stage", lambda *args, **kwargs: None)
    advance("authorization")
    pr = review.pull_request
    github_id = pr.repository.github_repository_id
    verify_grant = grant_checker(db, github, review)
    grant, full_name, token = verify_grant(enforce_policy=True)
    db.commit()
    advance("diff")
    metadata, comparison = get_diff(github, token, full_name, review,
                                    observe_base=lambda base: advance("diff", pin=base))
    context, locations = build_context(metadata, comparison, review.commit_sha)
    if context_settings.enabled:
        advance("context")
    _, full_name, token = verify_grant(grant)
    db.commit()
    supplemental = None
    if context_settings.enabled:
        supplemental = retrieve_repository_context(
            github, token, full_name, github_id, str(review.id), review.commit_sha,
            metadata, comparison, context_settings,
        )
    advance("screening")
    reserved = egress_verified = False
    invocation_started = usage = None
    parsed_response = False

    def authorize_invocation():
        nonlocal reserved, egress_verified, grant, invocation_started
        advance("provider")
        # Policy is current at the durable paid reservation boundary. After
        # reservation only authorization is rechecked; paid work is never replayed.
        grant, _, _ = verify_grant(grant, enforce_policy=True, base_sha=metadata["base"]["sha"])
        reserve_invocation(db, review, grant[1])
        reserved = True
        # Reservation commits and may wait. Retain the live connection lock
        # from this check through the actual HTTP call.
        verify_grant(grant)
        egress_verified = True
        invocation_started = monotonic()

    def record_usage(counts):
        nonlocal usage
        usage = counts

    try:
        options = {"supplemental": supplemental} if supplemental is not None else {}
        output, response_id = request_review(ai, context, before_send=authorize_invocation,
                                             record_usage=record_usage, **options)
        parsed_response = True
    finally:
        if invocation_started is not None:
            logger.info(
                "Review provider boundary review_id=%s parsed_response=%s elapsed_ms=%s usage=%s "
                "input_tokens=%s output_tokens=%s diff_context_bytes=%s changed_files=%s",
                review.id, parsed_response, int((monotonic() - invocation_started) * 1000),
                "reported" if usage is not None else "unknown_after_admission",
                usage["input_tokens"] if usage is not None else None,
                usage["output_tokens"] if usage is not None else None,
                len(context.encode()), len(locations),
            )
        if reserved:
            try:
                if egress_verified:
                    db.commit()  # Preserve any token rotation from the last live check.
            finally:
                release_invocation(db, review.id)
    advance("output")
    validate_review_locations(output, review.commit_sha, locations)
    if not isinstance(output, ReviewOutputV2):
        raise ReviewProcessingError("output")
    output = output.without_duplicates()
    repository_aware = bool(supplemental and supplemental.items)
    try:
        outcome = ProcessingOutcome(output=output,
                                    finding_anchors={} if supplemental is not None else
                                    diff_finding_anchors(comparison, output.findings),
                                    provenance=ReviewProvenance(
            version=1, provider="openai", model=ai.model, response_id=response_id,
            commit_sha=review.commit_sha, base_sha=metadata["base"]["sha"],
            context_sha256=(supplemental.payload_sha256 if supplemental is not None
                            else hashlib.sha256(context.encode()).hexdigest()),
            review_mode="repository-aware" if repository_aware else "diff-only",
            prompt_version=prompt_version(repository_aware), finding_schema_version=FINDING_SCHEMA_VERSION,
            repository_context=supplemental.provenance() if supplemental is not None else None,
            file_count=len(locations), finding_count=len(output.findings)))
    except ValidationError:
        raise ReviewProcessingError("output") from None
    def authorize_validation():
        _, name, credential = verify_grant(grant)
        return name, credential

    identity = SnapshotIdentity(review_id=review.id, repository_id=github_id,
                                commit_sha=review.commit_sha, base_sha=outcome.provenance.base_sha)
    validation_enabled = review_validation_enabled()
    if validation_enabled and (checkpoint := db.info.get("review_checkpoint")):
        verify_grant(grant)
        checkpoint(outcome)
    validation = run_validation(identity, github, {path for path, lines in locations.items() if lines},
                                authorize_validation, enabled=validation_enabled, **validation_audit(db))
    verify_grant(grant)  # Keep the connection locked until the task persists its result.
    return outcome.model_copy(update={"validation": validation})
