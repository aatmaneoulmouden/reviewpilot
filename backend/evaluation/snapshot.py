"""Snapshot adapter for frozen synthetic pilot files."""

from hashlib import sha1

from app.config import RepositoryContextSettings
from app.reviews.repository_context import retrieve_repository_context

SETTINGS = RepositoryContextSettings(enabled=True)


class PilotSnapshot:
    def __init__(self, fixture):
        self.trees = {}
        self.blobs = {}
        for commit_sha, files in ((fixture.base_sha, fixture.base), (fixture.commit_sha, fixture.head)):
            entries = []
            for path, text in sorted(files.items()):
                body = text.encode()
                sha = sha1(f"blob {len(body)}\0".encode() + body, usedforsecurity=False).hexdigest()
                self.blobs[sha] = body
                entries.append({"path": path, "size": len(body), "sha": sha, "type": "blob", "mode": "100644"})
            self.trees[commit_sha] = entries

    def snapshot_tree_sha(self, token, full_name, commit_sha, deadline):
        return commit_sha

    def snapshot_tree(self, token, full_name, tree_sha, deadline):
        return self.trees[tree_sha]

    def snapshot_blob(self, token, full_name, sha, size, deadline):
        return self.blobs[sha]


def pilot_context(fixture, review_id):
    metadata = {"head": {"repo": {"id": 1}}, "base": {"sha": fixture.base_sha}}
    return retrieve_repository_context(
        PilotSnapshot(fixture), "", "synthetic/pilot", 1, review_id, fixture.commit_sha,
        metadata, fixture.comparison(), SETTINGS,
    )
