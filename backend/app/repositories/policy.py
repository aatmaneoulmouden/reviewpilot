"""Policy matching and bounded live GitHub observations. No model calls."""

from pathlib import PurePosixPath
from typing import Literal

from sqlalchemy import select

from app.models import MonitoredRepository
from app.github.service import GitHubError

Language = Literal["Python", "JavaScript", "TypeScript", "Java", "Go"]
EXTENSIONS: dict[str, Language] = {
    ".py": "Python", ".pyi": "Python",
    ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".ts": "TypeScript", ".tsx": "TypeScript", ".mts": "TypeScript", ".cts": "TypeScript",
    ".java": "Java", ".go": "Go",
}


def valid_branch_rule(rule: str) -> bool:
    ref = rule[:-2] if rule.endswith("/*") else rule
    return bool(
        ref and not ref.startswith("-") and not ref.endswith(".")
        and not any(marker in ref for marker in ("..", "@{"))
        and ref != "@" and ref != "HEAD"
        and not any(ord(ch) <= 32 or ord(ch) == 127 or ch in "~^:?*[\\" for ch in ref)
        and all(part and not part.startswith(".") and not part.endswith(".lock") for part in ref.split("/"))
    )


def matches_branch(rules, ref):
    return rules is None or bool(ref and any(
        ref.startswith(rule[:-1]) and len(ref) > len(rule) - 1 if rule.endswith("/*") else ref == rule
        for rule in rules
    ))


def changed_languages(files):
    result = set()
    for file in files:
        # A textual unified hunk is positive evidence. Patchless metadata
        # cannot distinguish binaries, mode changes, and truncated patches.
        if not isinstance(file, dict) or not isinstance(file.get("filename"), str):
            raise GitHubError(502, "Changed-file metadata is unavailable", "invalid_response")
        patch = file.get("patch")
        if not isinstance(patch, str) or not patch.startswith("@@ "):
            continue
        path = PurePosixPath(file["filename"])
        if language := EXTENSIONS.get(path.suffix.lower()):
            result.add(language)
    return result


def subscriptions(db, repository_id, connections):
    if not connections:
        return {}
    owners = {connection.id: connection.user_id for connection in connections}
    return {row.github_connection_id: row for row in db.scalars(select(MonitoredRepository).where(
        MonitoredRepository.repository_id == repository_id,
        MonitoredRepository.github_connection_id.in_(owners),
        MonitoredRepository.is_active.is_(True),
    ).execution_options(populate_existing=True)) if row.user_id == owners[row.github_connection_id]}


def evaluate(policy, github, token, name, repository_id, number, *, expected=None, cache=None):
    """Return (reason, snapshot). An unrestricted policy needs no extra GitHub calls."""
    if not policy.policy_enabled:
        return "monitoring_disabled", None
    if policy.branch_rules is None and policy.language_rules is None:
        return None, None
    snapshot = github.monitoring_snapshot(token, name, repository_id, number)
    head, base, ref, count = snapshot
    if expected is not None and (head != expected[0] or (expected[1] is not None and base != expected[1])):
        return "snapshot_changed", snapshot
    if not matches_branch(policy.branch_rules, ref):
        return "target_branch_excluded", snapshot
    if policy.language_rules is not None:
        if cache is None:
            cache = {}
        if snapshot not in cache:
            cache[snapshot] = changed_languages(
                github.monitoring_files(token, name, repository_id, number, snapshot))
        if not cache[snapshot].intersection(policy.language_rules):
            return "language_excluded", snapshot
    return None, snapshot
