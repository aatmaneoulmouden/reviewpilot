"""Stage only bounded regular Python blobs from the authorized immutable Git tree."""

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping
import re
from time import monotonic
import unicodedata

from app.reviews.references import valid_path
from app.reviews.repository_context import SnapshotSource
from app.security.screening import Screening
from app.validation.contracts import SHA, SnapshotIdentity
from app.validation.policy import LIMITS


class SnapshotUnavailable(Exception):
    pass


def stageable_path(path: str) -> bool:
    return (valid_path(path) and path.endswith(".py") and ":" not in path
            and all(not part.startswith((".", "-")) for part in path.split("/"))
            and all(not unicodedata.category(char).startswith("C") for char in path))


@dataclass(frozen=True)
class Snapshot:
    identity: SnapshotIdentity
    files: Mapping[str, bytes] = field(repr=False)


def prepare_snapshot(source: SnapshotSource, token: str, full_name: str,
                     identity: SnapshotIdentity, changed_paths: set[str]) -> Snapshot:
    deadline = monotonic() + LIMITS.snapshot_seconds
    selected = {path for path in changed_paths if path.endswith(".py")}
    if len(selected) > LIMITS.max_files or not all(map(stageable_path, selected)):
        raise SnapshotUnavailable()
    if not selected:
        return Snapshot(identity, MappingProxyType({}))
    tree_sha = source.snapshot_tree_sha(token, full_name, identity.commit_sha, deadline)
    entries = source.snapshot_tree(token, full_name, tree_sha, deadline)
    if len(entries) > LIMITS.max_tree_entries:
        raise SnapshotUnavailable()
    planned = {}
    total = 0
    normalized = set()
    screening = Screening()
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            raise SnapshotUnavailable()
        path = entry["path"]
        if path not in selected:
            continue
        sha, size = entry.get("sha"), entry.get("size")
        key = unicodedata.normalize("NFC", path).casefold()
        if (key in normalized or entry.get("type") != "blob" or entry.get("mode") != "100644"
                or not isinstance(sha, str) or not re.fullmatch(SHA, sha)
                or type(size) is not int or not 0 <= size <= LIMITS.max_file_bytes
                or screening.text(path).detected):
            raise SnapshotUnavailable()
        normalized.add(key)
        total += size
        if total > LIMITS.max_source_bytes:
            raise SnapshotUnavailable()
        planned[path] = (sha, size)
    if planned.keys() != selected:
        raise SnapshotUnavailable()
    files = {path: source.snapshot_blob(token, full_name, *planned[path], deadline) for path in sorted(planned)}
    if (monotonic() >= deadline or any(
            type(content) is not bytes or len(content) != planned[path][1] or b"\x00" in content
            for path, content in files.items())):
        raise SnapshotUnavailable()
    return Snapshot(identity, MappingProxyType(files))
