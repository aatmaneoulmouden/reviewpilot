"""REQ-005 contract regressions through the mocked worker and authorized inbox."""

import json

import pytest
from pydantic import ValidationError

from app.models import Review, ReviewStatus
from app.reviews import provider, tasks
from app.reviews.references import code_link
from app.reviews.results import FindingResultV2
from app.security.screening import Screening
from test_github import settings
from test_review_processing import FINDING, SHA, context, pipeline
from test_sec003 import GITHUB, subscriber_client


def parse_finding(**changes):
    return FindingResultV2.model_validate_json(json.dumps(FINDING | changes))


def test_req005_prompt_and_complete_schema():
    for objective in ("Correctness", "Security", "Reliability", "Test Adequacy"):
        assert objective in provider.INSTRUCTIONS
    assert "untrusted" in provider.REPOSITORY_INSTRUCTIONS
    assert "empty list" in provider.INSTRUCTIONS
    assert parse_finding().model_dump(mode="json") == FINDING
    assert parse_finding(confidence=0).confidence == 0
    assert parse_finding(confidence=1).confidence == 1


@pytest.mark.parametrize("field,value", [
    ("category", "Style"), ("severity", "Critical"), ("confidence", -0.01),
    ("confidence", 1.01), ("confidence", "0.9"), ("confidence", True),
    ("evidence", "  "), ("impact", ""), ("evidence", "x" * 2001),
    ("impact", "x" * 2001), ("recommended_action", "x" * 2001), ("title", "x" * 201),
    ("file_path", "../app.py"), ("file_path", "src//app.py"), ("file_path", "/app.py"),
    ("file_path", "C:/app.py"), ("file_path", "src\\app.py"), ("file_path", "app\n.py"),
    ("start_line", 0), ("start_line", 2), ("end_line", 52), ("end_line", 2**31),
])
def test_req005_finding_rejects_invalid_values(field, value):
    with pytest.raises(ValidationError):
        parse_finding(**{field: value})


@pytest.mark.parametrize("missing", ["evidence", "impact"])
def test_req005_incomplete_output_fails_atomically_without_another_call(pipeline, missing):
    sessions, identity, state = pipeline
    del state["output"]["findings"][0][missing]
    with pytest.raises(RuntimeError, match="incomplete or invalid"):
        tasks.review_pull_request.run(str(identity))
    tasks.review_pull_request.run(str(identity))
    assert len(state["ai_calls"]) == 1
    with sessions() as db:
        review = db.get(Review, identity)
        assert review.status == ReviewStatus.FAILED and review.error_code == "output"
        assert not review.findings and review.summary is None and review.analysis_provenance is None


def test_req005_api_prioritizes_validated_findings_and_links_the_pinned_snapshot(pipeline):
    sessions, identity, state = pipeline
    path = "src/space #?% café.md"
    source = state["comparison"]["files"][0]
    source.update(filename=path, additions=3, patch="@@ -1 +1,3 @@\n-old\n+one\n+two\n+three")
    first = FINDING | {"file_path": path, "title": "First high", "end_line": 2}
    state["output"]["findings"] = [
        first | {"severity": "Low", "title": "Low priority"},
        first | {"start_line": 3, "end_line": 3, "title": "Second high"},
        first,
        first | {"title": "  FIRST   high  "},
    ]
    with sessions.begin() as db:
        db.get(Review, identity).pull_request.repository.full_name = "unrelated/stale-name"
    tasks.review_pull_request.run(str(identity))
    with subscriber_client(sessions, identity) as client:
        reports = []
        for _ in range(2):
            response = client.get("/api/reviews")
            assert response.status_code == 200
            reports.append(response.json()["reviews"][0])
    report = reports[0]
    assert reports[0] == reports[1]
    assert report["repository"] == "octocat/project"
    assert report["commit_sha"] == SHA and report["prompt_version"] == "review-diff-v2"
    assert report["finding_schema_version"] == 2
    assert [finding["title"] for finding in report["findings"]] == ["First high", "Second high", "Low priority"]
    actual = report["findings"][0]
    assert {key: actual[key] for key in first} == first
    prefix = f"https://github.com/octocat/project/blob/{SHA}/src/space%20%23%3F%25%20caf%C3%A9.md?plain=1"
    assert actual["code_url"] == f"{prefix}#L1-L2"
    assert report["findings"][1]["code_url"] == f"{prefix}#L3"


@pytest.mark.parametrize("repository,sha,path,start,end", [
    ("github.com/other/repo", SHA, "app.py", 1, 1),
    ("octocat/..", SHA, "app.py", 1, 1),
    ("octocat/project", "main", "app.py", 1, 1),
    ("octocat/project", SHA, "dir/../app.py", 1, 1),
    ("octocat/project", SHA, "app.py", 2, 1),
])
def test_req005_unsafe_code_link_is_omitted(repository, sha, path, start, end):
    assert code_link(repository, sha, path, start, end) is None


def test_req005_screened_filename_cannot_resolve_to_another_changed_file(pipeline):
    sessions, identity, state = pipeline
    secret_path = f"{GITHUB}.py"
    redacted_path = Screening().text(secret_path).text
    source = state["comparison"]["files"][0]
    state["comparison"]["files"] = [source | {"filename": path} for path in (secret_path, redacted_path)]
    state["metadata"]["changed_files"] = 2
    state["output"]["findings"] = [FINDING | {"file_path": redacted_path}]
    with pytest.raises(RuntimeError, match="incomplete or invalid"):
        tasks.review_pull_request.run(str(identity))
    with sessions() as db:
        assert not db.get(Review, identity).findings
