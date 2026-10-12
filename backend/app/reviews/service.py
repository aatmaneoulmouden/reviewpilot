"""Worker-only retrieval, AI analysis and validation. The task owns persistence."""

import hashlib
import json
import re

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_github_settings, get_review_ai_settings
from app.github.service import GitHubError, GitHubService
from app.models import ConnectionStatus, GitHubConnection, MonitoredRepository, Review
from app.reviews.provider import request_review
from app.reviews.results import ProcessingOutcome, ReviewProcessingError, ReviewProvenance

MAX_CONTEXT_BYTES = 80_000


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
            if (not isinstance(path, str) or not 1 <= len(path) <= 512 or path.startswith("/")
                    or "\\" in path or any(p in {"", ".", ".."} for p in path.split("/"))
                    or path in locations or not isinstance(patch, str) or not patch
                    or len(patch.encode()) > MAX_CONTEXT_BYTES
                    or type(item["additions"]) is not int or type(item["deletions"]) is not int
                    or item["additions"] < 0 or item["deletions"] < 0):
                raise ReviewProcessingError("context")
            locations[path] = patch_lines(patch, item["additions"], item["deletions"])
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


def process_pull_request_review(db: Session, review: Review) -> ProcessingOutcome:
    try:
        ai = get_review_ai_settings()
        github = GitHubService(get_github_settings())
    except (ValueError, GitHubError):
        raise ReviewProcessingError("configuration") from None
    pr = review.pull_request
    connection = db.scalar(select(GitHubConnection).join(
        MonitoredRepository, MonitoredRepository.github_connection_id == GitHubConnection.id,
    ).where(MonitoredRepository.repository_id == pr.repository_id,
            MonitoredRepository.user_id == GitHubConnection.user_id,
            MonitoredRepository.is_active.is_(True),
            GitHubConnection.status == ConnectionStatus.CONNECTED,
            GitHubConnection.installation_id.is_not(None)).order_by(GitHubConnection.id).limit(1))
    if connection is None:
        raise ReviewProcessingError("authorization")
    try:
        metadata, comparison = github.review_context(connection.installation_id, pr.repository.full_name,
                                                     pr.repository.github_repository_id, pr.number, review.commit_sha)
    except GitHubError as exc:
        raise ReviewProcessingError("context" if exc.health == "context_limit" else "github") from None
    context, locations = build_context(metadata, comparison, review.commit_sha)
    output, response_id = request_review(ai, context)
    if output.commit_sha != review.commit_sha:
        raise ReviewProcessingError("output")
    for finding in output.findings:
        supported = locations.get(finding.file_path, set())
        if not all(line in supported for line in range(finding.start_line, finding.end_line + 1)):
            raise ReviewProcessingError("output")
    try:
        return ProcessingOutcome(output=output, provenance=ReviewProvenance(
            version=1, provider="openai", model=ai.model, response_id=response_id,
            commit_sha=review.commit_sha, base_sha=metadata["base"]["sha"],
            context_sha256=hashlib.sha256(context.encode()).hexdigest(),
            file_count=len(locations), finding_count=len(output.findings)))
    except ValidationError:
        raise ReviewProcessingError("output") from None
