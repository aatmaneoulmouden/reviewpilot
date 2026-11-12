"""Deterministic, per-review context selection and screened prompt assembly."""

from collections import Counter
from dataclasses import asdict, dataclass, field
from fnmatch import fnmatchcase
from hashlib import sha256
from heapq import nsmallest
import json
from pathlib import PurePosixPath
import re
from time import monotonic
from typing import Callable, Protocol

from app.config import RepositoryContextSettings
from app.github.service import GitHubError
from app.reviews.results import ContextItem, RepositoryContextProvenance, ReviewProcessingError
from app.security.screening import Screening

SOURCE_EXTENSIONS = frozenset({
    ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs", ".java", ".rb",
})
EXCLUDED_DIRECTORIES = frozenset({
    ".git", ".venv", "venv", "node_modules", "vendor", "dist", "build", "coverage",
    "__pycache__", ".cache", "generated", "target", ".ssh", ".aws", "secrets", "credentials",
})
EXCLUDED_EXTENSIONS = frozenset({".lock", ".pem", ".key", ".p12", ".pfx", ".crt", ".der", ".jks"})
EXCLUDED_NAMES = frozenset({
    ".npmrc", ".pypirc", ".netrc", ".git-credentials", "package-lock.json", "npm-shrinkwrap.json",
    "pnpm-lock.yaml", "pipfile.lock", "id_rsa", "id_ed25519",
})
TEST_CONFIG = frozenset({
    "pytest.ini", "tox.ini", "conftest.py", "jest.config.js", "jest.config.ts",
    "vitest.config.js", "vitest.config.ts",
})
DEPENDENCIES = {
    "requirements.txt": {".py", ".pyi"}, "pyproject.toml": {".py", ".pyi"},
    "setup.cfg": {".py", ".pyi"}, "package.json": {".js", ".jsx", ".ts", ".tsx"},
    "tsconfig.json": {".ts", ".tsx"}, "go.mod": {".go"}, "cargo.toml": {".rs"},
}
GUIDANCE = frozenset({"agents", "readme", "contributing", "architecture", "guidelines", "policy", "development"})
IDENTIFIERS = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
IMPORTS = re.compile(
    r"""\b(?:from\s+([.\w]+)\s+import|import\s+([\w.]+)|(?:from\s+|require\(\s*)['"]([./\w@-]+)['"])"""
)
HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


class SnapshotSource(Protocol):
    def snapshot_tree_sha(self, token: str, full_name: str, commit_sha: str, deadline: float) -> str: ...
    def snapshot_tree(self, token: str, full_name: str, tree_sha: str, deadline: float) -> list[dict]: ...
    def snapshot_blob(self, token: str, full_name: str, sha: str, size: int, deadline: float) -> bytes: ...


@dataclass(frozen=True)
class Candidate:
    path: str
    sha: str
    size: int
    snapshot_sha: str
    side: str
    kind: str
    reason: str
    score: int
    anchor: int = 1


@dataclass
class SnapshotSignals:
    direct: dict[str, int] = field(default_factory=dict)
    paths: set[PurePosixPath] = field(default_factory=set)
    imports: set[str] = field(default_factory=set)
    symbols: set[str] = field(default_factory=set)


def signals(files: list[dict], side: str, base_lines_valid: bool) -> SnapshotSignals:
    result = SnapshotSignals()
    for item in files:
        status = item["status"]
        path = item["filename"]
        if not isinstance(status, str):
            continue
        if side == "base":
            if status not in {"removed", "renamed"}:
                continue
            if status == "renamed":
                path = item.get("previous_filename")
                if not isinstance(path, str):
                    continue
        elif status == "removed":
            continue
        result.paths.add(PurePosixPath(path))
        anchor = first_line = None
        cursor = 1
        marker = "-" if side == "base" else "+"
        for line in item["patch"].split("\n"):
            if hunk := HUNK.match(line):
                cursor = int(hunk[1 if side == "base" else 2])
                if first_line is None:
                    first_line = cursor
            elif line.startswith((" ", marker)):
                if line.startswith(marker) and anchor is None:
                    anchor = cursor
                cursor += 1
                code = line[1:]
                result.symbols.update(word.lower() for word in IDENTIFIERS.findall(code) if len(word) >= 3)
                for match in IMPORTS.finditer(code):
                    target = next(group for group in match.groups() if group is not None)
                    module = target.rstrip("/").rsplit("/", 1)[-1]
                    if not PurePosixPath(module).suffix.lower() in SOURCE_EXTENSIONS:
                        module = module.rsplit(".", 1)[-1]
                    result.imports.add(PurePosixPath(module).stem.lower())
        result.direct[path] = max(1, (anchor or first_line or 1) if side == "head" or base_lines_valid else 1)
    return result


def eligible(path: str, settings: RepositoryContextSettings) -> bool:
    if (not 1 <= len(path) <= 512 or "\\" in path or not path.isprintable()
            or any(part in {"", ".", ".."} for part in path.split("/"))):
        return False
    lower = PurePosixPath(path.lower())
    if (any(part in EXCLUDED_DIRECTORIES or part.startswith(".env") for part in lower.parts)
            or lower.name in EXCLUDED_NAMES or lower.suffix in EXCLUDED_EXTENSIONS
            or lower.name.endswith((".min.js", ".min.css", ".generated.py", ".generated.ts"))
            or any(fnmatchcase(path, pattern) for pattern in settings.excluded_patterns)):
        return False
    return lower.suffix in settings.allowed_extensions


def rank(entry: dict, sha: str, side: str, changed: SnapshotSignals,
         settings: RepositoryContextSettings) -> Candidate | None:
    if not isinstance(entry, dict) or entry.get("type") != "blob" or entry.get("mode") not in {"100644", "100755"}:
        return None
    path, blob_sha, size = entry.get("path"), entry.get("sha"), entry.get("size")
    if (not isinstance(path, str) or not eligible(path, settings)
            or not isinstance(blob_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", blob_sha)
            or type(size) is not int or size <= 0):
        return None
    file = PurePosixPath(path)
    suffix, stem, name = file.suffix.lower(), file.stem.lower(), file.name.lower()
    applicable = any(file.parent == change.parent or file.parent in change.parents for change in changed.paths)
    same_language = any(change.suffix.lower() == suffix for change in changed.paths)
    config = name in TEST_CONFIG and applicable
    test = any(stem in {f"test_{change.stem.lower()}", f"{change.stem.lower()}_test",
                        f"{change.stem.lower()}.test", f"{change.stem.lower()}.spec"}
               for change in changed.paths)
    guidance = suffix in {".md", ".rst"} and stem in GUIDANCE and (
        applicable or (file.parent == PurePosixPath("docs") and stem == "architecture"))
    dependency = applicable and any(change.suffix.lower() in DEPENDENCIES.get(name, ()) for change in changed.paths)
    if config or test:
        kind, reason, score = "test", "test_configuration" if config else "associated_test", 75
    elif guidance:
        kind, reason, score = "guidance", "applicable_guidance", 65
    elif dependency:
        kind, reason, score = "dependency", "language_manifest", 55
    elif suffix in SOURCE_EXTENSIONS and stem in changed.imports:
        kind, reason, score = "related_source", "module_import", 90
    elif suffix in SOURCE_EXTENSIONS and same_language and applicable and stem in changed.symbols:
        kind, reason, score = "related_source", "nearby_symbol_match", 50
    else:
        kind, reason, score = "nearby_source", "changed_path", 0
    if path in changed.direct and (score or suffix in SOURCE_EXTENSIONS):
        reason, score = "changed_path", 110
    if not score:
        return None
    return Candidate(path, blob_sha, size, sha, side, kind, reason, score + (side == "head"),
                     changed.direct.get(path, 1))


@dataclass
class SupplementalContext:
    settings: RepositoryContextSettings
    repository_id: int
    review_id: str
    files: list[tuple[Candidate, str]] = field(default_factory=list, repr=False)
    omissions: Counter[str] = field(default_factory=Counter)
    items: list[ContextItem] = field(default_factory=list)
    payload_sha256: str | None = None

    def assemble(self, source: dict, screening: Screening) -> str:
        # Discover secrets across the complete decoded files and PR input
        # before selecting any whole-line excerpt or serializing JSON.
        screening.tree(source)
        for candidate, text in self.files:
            screening.text(candidate.path)
            screening.text(text)
        diff = screening.tree(source)
        encoded_diff = json.dumps(diff, ensure_ascii=False)
        if len(encoded_diff.encode()) > 80_000:
            raise ReviewProcessingError("screening")

        evidence = []
        for candidate, text in self.files:
            safe_path = screening.text(candidate.path).text
            safe_text = screening.text(text).text
            excerpt = excerpt_lines(safe_text, candidate.anchor, self.settings.max_excerpt_bytes)
            if excerpt is None:
                self.omissions["excerpt_limit"] += 1
                continue
            content, start, end, truncated = excerpt
            content = screening.text(content).text
            if len(content.encode()) > self.settings.max_excerpt_bytes:
                self.omissions["excerpt_limit"] += 1
                continue
            item = ContextItem(path=safe_path, snapshot_sha=candidate.snapshot_sha, side=candidate.side,
                               context_type=candidate.kind, score=candidate.score, reason=candidate.reason,
                               start_line=start, end_line=end, truncated=truncated)
            entry = {"repository_id": self.repository_id, **item.model_dump(), "content": content}
            assembled = json.dumps({**diff, "repository_context": [*evidence, entry]}, ensure_ascii=False)
            # Byte-level OpenAI BPE uses at most one ordinary token per UTF-8 byte.
            # Count the entire serialized supplement, including JSON framing.
            if len(assembled.encode()) - len(encoded_diff.encode()) > self.settings.max_tokens:
                self.omissions["token_budget"] += len(self.files) - len(self.items) - self.omissions["excerpt_limit"]
                break
            evidence.append(entry)
            self.items.append(item)
        final = json.dumps({**diff, "repository_context": evidence}, ensure_ascii=False) if evidence else encoded_diff
        self.payload_sha256 = sha256(final.encode()).hexdigest()
        return final

    def provenance(self) -> RepositoryContextProvenance:
        config = json.dumps(asdict(self.settings), sort_keys=True)
        omissions = dict(self.omissions)
        if not self.items and not omissions:
            omissions["assembly_incomplete"] = 1
        return RepositoryContextProvenance(
            repository_id=self.repository_id, review_id=self.review_id,
            configuration=f"snapshot-v1:{sha256(config.encode()).hexdigest()}",
            status=("fallback" if not self.items else "partial" if omissions else "complete"),
            items=self.items, omissions=omissions,
        )


def excerpt_lines(text: str, anchor: int, max_bytes: int) -> tuple[str, int, int, bool] | None:
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    if not lines:
        return None
    anchor = min(anchor, len(lines)) - 1
    start = end = anchor
    remaining = max_bytes - len(lines[anchor].encode())
    if remaining < 0 or not text.strip():
        return None
    # Expand by contiguous lines. Prefer preceding context on distance ties.
    while start > 0 or end + 1 < len(lines):
        before = len(lines[start - 1].encode()) + 1 if start > 0 else remaining + 1
        after = len(lines[end + 1].encode()) + 1 if end + 1 < len(lines) else remaining + 1
        if before <= remaining and (after > remaining or anchor - start <= end - anchor):
            start -= 1
            remaining -= before
        elif after <= remaining:
            end += 1
            remaining -= after
        else:
            break
    return "\n".join(lines[start:end + 1]), start + 1, end + 1, start > 0 or end + 1 < len(lines)


def retrieve_repository_context(
    github: SnapshotSource, token: str, full_name: str, repository_id: int, review_id: str,
    head_sha: str, metadata: dict, comparison: dict, settings: RepositoryContextSettings,
) -> SupplementalContext:
    result = SupplementalContext(settings, repository_id, review_id)
    deadline = monotonic() + settings.timeout_seconds
    remaining_requests = settings.max_github_requests

    def request(operation: Callable, *args):
        nonlocal remaining_requests
        if not remaining_requests:
            raise GitHubError(503, "GitHub context request limit reached", "request_limit")
        remaining_requests -= 1
        return operation(token, full_name, *args, deadline)

    def omit_error(error: GitHubError, *, snapshot: bool = False) -> bool:
        if error.health in {"forbidden", "invalid_credentials", "suspended"}:
            raise ReviewProcessingError("authorization") from None
        reason = error.health
        if error.status_code == 404:
            reason = "snapshot_unavailable" if snapshot else "file_unavailable"
        result.omissions[reason] += 1
        return reason in {"request_limit", "context_timeout", "rate_limit", "unavailable"}

    head_repo = metadata["head"].get("repo")
    base_sha = metadata["base"]["sha"]
    merge_base = comparison.get("merge_base_commit")
    base_lines_valid = isinstance(merge_base, dict) and merge_base.get("sha") == base_sha

    def candidate_key(item: Candidate) -> tuple[int, str, str]:
        return -item.score, item.path, item.side

    candidates = []
    total_candidates = 0
    for side, sha in (("head", head_sha), ("base", base_sha)):
        if side == "head" and (not isinstance(head_repo, dict) or head_repo.get("id") != repository_id):
            result.omissions["head_repository_unavailable"] += 1
            continue
        changed = signals(comparison["files"], side, base_lines_valid)
        if not changed.paths:
            continue
        try:
            tree_sha = request(github.snapshot_tree_sha, sha)
            entries = request(github.snapshot_tree, tree_sha)
        except GitHubError as error:
            if omit_error(error, snapshot=True):
                break
            continue
        def relevant_entries():
            nonlocal total_candidates
            for entry in entries:
                candidate = rank(entry, sha, side, changed, settings)
                if candidate is not None:
                    total_candidates += 1
                    yield candidate

        candidates.extend(nsmallest(settings.max_candidates, relevant_entries(), key=candidate_key))

    ordered = sorted(candidates, key=candidate_key)
    if total_candidates > settings.max_candidates:
        result.omissions["candidate_limit"] += total_candidates - settings.max_candidates
    seen = set()
    fetched_bytes = fetched_files = 0
    for candidate in ordered[:settings.max_candidates]:
        identity = (candidate.snapshot_sha, candidate.path)
        if identity in seen:
            continue
        seen.add(identity)
        if fetched_files >= settings.max_files:
            result.omissions["file_count_limit"] += 1
            continue
        if candidate.size > settings.max_file_bytes:
            result.omissions["file_size_limit"] += 1
            continue
        if fetched_bytes + candidate.size > settings.max_total_bytes:
            result.omissions["total_bytes_limit"] += 1
            continue
        try:
            # Charge attempts against the byte and file budgets even on malformed replies.
            fetched_files += 1
            fetched_bytes += candidate.size
            body = request(github.snapshot_blob, candidate.sha, candidate.size)
            text = body.decode("utf-8")
            if any(ord(char) < 32 and char not in "\r\t\n" or 127 <= ord(char) < 160 for char in text):
                raise ValueError()
            if text.startswith("version https://git-lfs.github.com/spec/v1\n"):
                raise ValueError()
            result.files.append((candidate, text))
        except (UnicodeError, ValueError):
            result.omissions["unsupported_content"] += 1
        except GitHubError as error:
            if omit_error(error):
                break
    if not result.files and not result.omissions:
        result.omissions["no_relevant_files"] += 1
    return result
