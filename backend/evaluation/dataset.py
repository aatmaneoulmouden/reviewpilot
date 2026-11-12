"""Frozen synthetic snapshots and GitHub-shaped comparison fixtures."""

from collections import Counter
from dataclasses import dataclass
from difflib import unified_diff
from hashlib import sha256
import json
from pathlib import Path
import re

DATASET = Path(__file__).parent / "datasets" / "pilot-v1"
PILOT_IDS = tuple(f"PR-{number:02}" for number in range(1, 26))
LABEL_KEYS = {
    "groundtruth", "expectedfinding", "expectedseverity", "expectedissue",
    "evidenceterms", "acceptableremediation", "adjudication", "matchingrules",
}
VISIBLE_CONTEXT_KEYS = {"commit_sha", "base_sha", "title", "description", "files"}


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def validate_tree(tree):
    if not isinstance(tree, dict) or not tree:
        raise ValueError("Empty or invalid snapshot")
    for path, source in tree.items():
        if (not re.fullmatch(r"[A-Za-z0-9_./-]+", path)
                or any(part in {"", ".", ".."} for part in path.split("/"))
                or not isinstance(source, str) or not source.endswith("\n") or "\r" in source):
            raise ValueError("Invalid snapshot file")


@dataclass(frozen=True)
class Fixture:
    base: dict[str, str]
    head: dict[str, str]

    @property
    def commit_sha(self):
        # Git-shaped opaque identifiers derived from canonical snapshot hashes.
        return digest(self.head)[:40]

    @property
    def base_sha(self):
        return digest(self.base)[:40]

    def comparison(self):
        files = []
        for path in sorted(self.base.keys() | self.head.keys()):
            before, after = self.base.get(path), self.head.get(path)
            if before == after:
                continue
            diff = list(unified_diff((before or "").splitlines(), (after or "").splitlines(),
                                     lineterm=""))[2:]
            files.append({
                "filename": path,
                "status": "added" if before is None else "removed" if after is None else "modified",
                "patch": "\n".join(diff),
                "additions": sum(line.startswith("+") for line in diff),
                "deletions": sum(line.startswith("-") for line in diff),
            })
        return {"files": files, "merge_base_commit": {"sha": self.base_sha}}

    def context(self):
        from app.reviews.service import build_context

        return build_context(
            {"base": {"sha": self.base_sha}, "title": "Update implementation", "body": ""},
            self.comparison(), self.commit_sha,
        )


@dataclass(frozen=True)
class Scenario:
    entry: dict
    fixture: Fixture
    label: dict

    @property
    def id(self):
        return self.entry["id"]

    def counterpart(self):
        if not self.entry["corrected_counterpart"]:
            raise ValueError("No corrected counterpart")
        return Fixture(self.fixture.head, self.fixture.base)


def check_isolation(context, labels, *, allow_supplemental=False):
    """Reject unexpected fields and exact evaluator phrases in actual request content."""
    data = json.loads(context)
    supplemental = data.pop("repository_context", []) if allow_supplemental else []
    if (set(data) != VISIBLE_CONTEXT_KEYS
            or any(set(file) != {"path", "status", "patch"} for file in data["files"])):
        raise ValueError("Unexpected model context fields")
    def normalize(value):
        return " ".join(re.findall(r"[a-z0-9]+", value.lower()))

    visible_strings = [data["title"], data["description"]]
    for file in data["files"]:
        visible_strings.extend(file.values())
    for entry in supplemental:
        visible_strings.extend(value for value in entry.values() if isinstance(value, str))
    for value in visible_strings:
        identifiers = re.sub(r"[_-]", "", value.lower())
        if any(re.search(r"\b" + re.escape(key) + r"\b", identifiers) for key in LABEL_KEYS):
            raise ValueError("Evaluator marker in model context")
    visible = [f" {normalize(value)} " for value in visible_strings]
    for identity, label in labels.items():
        phrases = [identity, label["evidence"]]
        if issue := label["issue"]:
            phrases.extend([issue["category"], issue["acceptable_remediation"]])
        if any(f" {normalize(phrase)} " in value for phrase in phrases for value in visible):
            raise ValueError("Evaluator label in model context")


def load_dataset(root=DATASET):
    manifest = load_json(root / "manifest.json")
    base = load_json(root / "fixtures/base.json")
    labels = load_json(root / "ground_truth/labels.json")
    entries = manifest["scenarios"]
    if (manifest["version"] != "pilot-v1" or manifest["evaluation_schema"] != 1
            or manifest["baseline"] != "fixtures/base.json"
            or [entry["id"] for entry in entries] != list(PILOT_IDS)
            or set(labels) != set(PILOT_IDS)
            or Counter(entry["category"] for entry in entries) !=
            {"seeded": 18, "test_gap": 3, "clean": 4}
            or digest(labels) != manifest["labels_sha256"]):
        raise ValueError("Invalid pilot manifest or labels")
    validate_tree(base)
    base_hash = digest(base)
    scenarios = []
    for entry in entries:
        identity = entry["id"]
        label = labels[identity]
        if (not re.fullmatch(r"fixtures/[a-f0-9]{12}\.json", entry["fixture"])
                or entry["ground_truth"] != f"ground_truth/labels.json#{identity}"
                or (label["issue"] is None) != (entry["category"] == "clean")):
            raise ValueError("Invalid pilot scenario references")
        changes = load_json(root / entry["fixture"])
        validate_tree(changes)
        head = base | changes
        if (entry["base_snapshot"] != base_hash or digest(changes) != entry["content_sha256"]
                or digest(head) != entry["head_snapshot"]
                or any(base.get(path) == content for path, content in changes.items())
                or any(path not in head for path in label["context_files"])):
            raise ValueError("Pilot snapshot does not match manifest")
        fixture = Fixture(base, head)
        context, locations = fixture.context()
        regions = [{"file": label["affected_file"], "region": label["region"]}, *label.get("alternate_regions", [])]
        for region in regions:
            lo, hi = region["region"]
            if not 1 <= lo <= hi or not set(range(lo, hi + 1)) <= locations.get(region["file"], set()):
                raise ValueError("Invalid ground-truth location")
        check_isolation(context, labels)
        scenarios.append(Scenario(entry, fixture, label))
    return manifest, scenarios
