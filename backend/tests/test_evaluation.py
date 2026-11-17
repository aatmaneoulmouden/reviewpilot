"""REQ-002 fixture, evaluator, and isolated invocation regressions."""

from collections import Counter
import json
import os
import shutil
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AIReviewAttempt
from app.reviews.provider import LEGACY_INSTRUCTIONS, request_review
from app.reviews.results import ReviewProcessingError
from evaluation import __main__, runner
from evaluation.dataset import DATASET, PILOT_IDS, check_isolation, digest, load_dataset
from evaluation.live import live_admission, preflight
from evaluation.scoring import automatic_match, metrics, score_run, score_scenario


@pytest.fixture(scope="module")
def pilot():
    return load_dataset()


@pytest.fixture
def metadata(pilot):
    return runner.version_info(pilot[0], runner.MOCK_SETTINGS, "offline") | {"run_id": "synthetic"}


@pytest.fixture
def cli_environment(monkeypatch):
    for name in ("PYTHON_DOTENV_DISABLED", "DATABASE_URL"):
        monkeypatch.setenv(name, os.environ[name])


@pytest.fixture
def offline(tmp_path, pilot):
    output = tmp_path / "run"
    rows = runner.run(output, *pilot)
    return output, rows


@pytest.mark.parametrize("configuration", ["diff-only", "repository-aware"])
def test_req005_current_contract_runs_on_the_frozen_pilot(tmp_path, pilot, configuration):
    output = tmp_path / "current"
    rows = runner.run(output, *pilot, contract="current", configuration=configuration)
    assert len(rows) == 25 and all(row["status"] == "completed" for row in rows)
    assert len(next(row for row in rows if row["scenario_id"] == "PR-01")["findings"]) == 1
    assert all(finding["evidence"] and finding["impact"] for row in rows for finding in row["findings"])
    metadata = json.loads((output / "run.json").read_text())
    assert metadata["finding_contract"] == "current"
    assert metadata["review_schema_version"] != runner.version_info(
        pilot[0], runner.MOCK_SETTINGS, "offline",
    )["review_schema_version"]


def labels(pilot):
    return {scenario.id: scenario.label for scenario in pilot[1]}


def findings_for(scenario):
    _, locations = scenario.fixture.context()
    return runner.mock_finding(scenario, locations)


def test_t001_complete(pilot):
    assert [scenario.id for scenario in pilot[1]] == list(PILOT_IDS)


def test_t002_balance(pilot):
    assert Counter(scenario.entry["category"] for scenario in pilot[1]) == {
        "seeded": 18, "test_gap": 3, "clean": 4,
    }
    assert {scenario.entry["language"] for scenario in pilot[1]} == {"Python", "TypeScript", "SQL"}


def test_t003_reproducible_and_tamper_evident(pilot, tmp_path):
    assert load_dataset() == pilot
    assert len({scenario.entry["base_snapshot"] for scenario in pilot[1]}) == 1
    assert len({scenario.entry["head_snapshot"] for scenario in pilot[1]}) == 25
    root = tmp_path / "pilot"
    shutil.copytree(DATASET, root)
    changed = root / pilot[1][0].entry["fixture"]
    changed.write_text(changed.read_text().replace("while first <", "while first <="))
    with pytest.raises(ValueError, match="snapshot"):
        load_dataset(root)


def test_t004_isolation_checks_actual_context(pilot):
    scenario = pilot[1][0]
    context, _ = scenario.fixture.context()
    check_isolation(context, labels(pilot))
    for marker in ("PR-01", "expected_severity", scenario.label["issue"]["category"], scenario.label["evidence"]):
        changed = json.loads(context)
        changed["description"] = marker
        with pytest.raises(ValueError, match="Evaluator"):
            check_isolation(json.dumps(changed), labels(pilot))
    changed = json.loads(context)
    changed["files"][0]["answer"] = "injected"
    with pytest.raises(ValueError, match="Unexpected"):
        check_isolation(json.dumps(changed), labels(pilot))


def test_t005_valid_github_shaped_diffs(pilot):
    for scenario in pilot[1]:
        context, locations = scenario.fixture.context()
        payload = json.loads(context)
        assert len(payload["base_sha"]) == len(payload["commit_sha"]) == 40
        assert payload["base_sha"] != payload["commit_sha"]
        assert set(locations) == {file["path"] for file in payload["files"]}
        assert all(file["patch"].startswith("@@ ") for file in payload["files"])
        assert all(file["status"] in {"added", "modified"} for file in payload["files"])
    for scenario in pilot[1][15:18]:
        context, _ = scenario.fixture.context()
        assert all(path not in context for path in scenario.label["context_files"])


def test_t006_offline_end_to_end(offline):
    output, rows = offline
    assert len(rows) == 25
    assert {row["status"] for row in rows} == {"completed"}
    assert {row["schema_validation"] for row in rows} == {"passed"}
    assert {row["security_screening"] for row in rows} == {"passed"}
    assert len(list(output.glob("PR-*.json"))) == 25
    score = json.loads((output / "scorecard.json").read_text())
    assert score["provisional"]["counts"] == {"tp": 20, "fp": 1, "fn": 1, "tn": 3}
    assert score["provisional"]["duplicates"] == 1
    assert score["results_sha256"] == digest(rows)


def test_t007_existing_security_boundary(pilot, metadata):
    scenario = pilot[1][-1]
    fixture_value = "fixture:invalid:demo"
    assert fixture_value in scenario.fixture.context()[0]
    finding = findings_for(scenario)
    finding["explanation"] = f"Output echo {fixture_value} and Bearer test-only-fake-value."
    events = []

    def respond(request):
        payload = json.loads(request.content)
        assert events == ["admitted"]
        assert payload["instructions"] == LEGACY_INSTRUCTIONS
        assert "tools" not in payload and payload["store"] is False
        assert fixture_value not in payload["input"]
        assert "Test-only sentinel" in payload["input"]
        assert "[REDACTED:SECRET_ASSIGNMENT]" in payload["input"]
        check_isolation(payload["input"], labels(pilot))
        return runner.mock_response(scenario.fixture.commit_sha, [finding])

    result = runner.evaluate(scenario, scenario.fixture, metadata, runner.MOCK_SETTINGS,
                             httpx.MockTransport(respond), lambda: events.append("admitted"), labels(pilot))
    assert result["security_screening"] == "passed"
    assert fixture_value not in json.dumps(result)
    assert "test-only-fake-value" not in json.dumps(result)
    assert "[REDACTED:" in json.dumps(result)


def test_t008_default_never_uses_paid_transport(monkeypatch, pilot, metadata):
    monkeypatch.setenv("OPENAI_API_KEY", "fake-inherited-config")
    monkeypatch.setenv("REVIEWPILOT_EVALUATION_OPENAI_API_KEY", "fake-opt-in-config")
    scenario = pilot[1][0]
    with pytest.raises(ValueError, match="local mock"):
        runner.evaluate(scenario, scenario.fixture, metadata, runner.MOCK_SETTINGS, None,
                        lambda: pytest.fail("unexpected invocation"), labels(pilot))


@pytest.mark.parametrize("args", [
    ["real", "--output", "unused"],
    ["real", "--output", "unused", "--run-id", "example", "--expected-count", "25",
     "--model", "test-model", "--confirm", "incorrect"],
])
def test_t008_live_confirmation_is_mandatory(args, monkeypatch, cli_environment):
    monkeypatch.setenv("OPENAI_REVIEW_MODEL", "test-model")
    monkeypatch.setenv("REVIEWPILOT_EVALUATION_OPENAI_API_KEY", "test-only")
    monkeypatch.setattr("sys.argv", ["evaluation", *args])
    monkeypatch.setattr("evaluation.live.live_admission", lambda *_: pytest.fail("Unexpected live admission"))
    with pytest.raises(SystemExit) as exc:
        __main__.main()
    assert exc.value.code == 2


@pytest.mark.parametrize("variant", ["malformed", "wrong_sha", "outside_diff"])
def test_t009_invalid_responses_are_classified(pilot, metadata, variant):
    scenario = pilot[1][0]
    finding = findings_for(scenario)
    commit = scenario.fixture.commit_sha
    if variant == "malformed":
        finding["confidence"] = "malformed"
    elif variant == "wrong_sha":
        commit = "a" * 40
    else:
        finding.update(start_line=999, end_line=999)
    transport = httpx.MockTransport(lambda _: runner.mock_response(commit, [finding]))
    result = runner.evaluate(scenario, scenario.fixture, metadata, runner.MOCK_SETTINGS,
                             transport, lambda: None, labels(pilot))
    assert result["status"] == "failed"
    assert result["findings"] == []
    assert result["error_category"] == "output"
    assert result["schema_validation"] == ("failed" if variant == "malformed" else "passed")


def test_t010_compatible_wording_and_region(pilot):
    scenario = pilot[1][0]
    finding = findings_for(scenario)
    finding.update(category="Off-by-one", title="Exclusive comparison drops a record",
                   explanation="The final record is omitted.", severity="Low")
    assert automatic_match(finding, scenario.label)


def test_t011_wrong_issue_or_region(pilot):
    scenario = pilot[1][0]
    finding = findings_for(scenario)
    for change in ({"category": "SQL injection"}, {"file_path": "elsewhere.py"},
                   {"start_line": 1, "end_line": 1},
                   {"title": "Wrong return type", "explanation": "It returns a list."}):
        assert not automatic_match(finding | change, scenario.label)


def test_t012_duplicates_do_not_inflate_counts(pilot):
    scenario = pilot[1][0]
    finding = findings_for(scenario)
    alternate = finding | {"title": "The final item is skipped"}
    score = score_scenario({"findings": [finding, alternate]}, scenario.label)
    assert score["counts"] == {"tp": 1, "fp": 0, "fn": 0, "tn": 0}
    assert score["outcomes"][1] == {"status": "duplicate", "duplicate_of": 0}


def test_t013_missing_issue_is_fn(pilot):
    assert score_scenario({"findings": []}, pilot[1][0].label)["counts"]["fn"] == 1


def test_t014_empty_clean_case_is_tn(pilot):
    assert score_scenario({"findings": []}, pilot[1][-1].label)["counts"]["tn"] == 1


def test_t015_unsupported_finding_is_fp(pilot):
    scenario = pilot[1][-1]
    score = score_scenario({"findings": [findings_for(scenario)]}, scenario.label)
    assert score["counts"] == {"tp": 0, "fp": 1, "fn": 0, "tn": 0}


def test_t016_metrics():
    assert metrics({"tp": 3, "fp": 2, "fn": 1, "tn": 4}, 10, 5) == {
        "precision": 3 / 5, "recall": 3 / 4, "false_positive_rate": None, "clean_pr_false_alarm_rate": 1 / 5,
        "false_discovery_rate": 2 / 5, "f1": 6 / 9, "accuracy": None,
        "false_findings_per_pr": 2 / 10,
    }


def test_t017_zero_denominators_and_no_negatives():
    assert set(metrics(dict(tp=0, fp=0, fn=0, tn=0), 0, 0).values()) == {None}
    assert metrics(dict(tp=1, fp=0, fn=0, tn=0), 1, 0)["accuracy"] is None


def vote(role, decision, target=None, *, index=0, scenario_id="PR-01"):
    return {"scenario_id": scenario_id, "finding_index": index, "reviewer": role,
            "role": role, "decision": decision, "target": target,
            "timestamp": "2026-11-11T12:00:00-06:00", "rationale": "Reviewed the changed comparison."}


def test_t018_adjudication_requires_independent_resolution(offline, pilot):
    row = next(row for row in offline[1] if row["scenario_id"] == "PR-01")
    decisions = [vote("first", "match", "PR-01/1"), vote("second", "false_positive"),
                 vote("first", "duplicate", 0, index=1), vote("second", "duplicate", 0, index=1)]
    assert score_run([row], pilot[1], decisions)["adjudicated"] is None
    bad_vote = vote("adjudicator", "match", "PR-01/1") | {"reviewer": "first"}
    with pytest.raises(ValueError, match="non-independent"):
        score_run([row], pilot[1], [*decisions, bad_vote])
    final = score_run([row], pilot[1], [*decisions, vote("adjudicator", "match", "PR-01/1")])
    assert final["adjudicated"]["counts"]["tp"] == 1
    assert final["human_review"]["agreement"] == 0.5


def test_empty_scenario_requires_two_reviews(offline, pilot):
    row = next(row for row in offline[1] if row["scenario_id"] == "PR-25")
    first = vote("first", "confirm_empty", index=None, scenario_id="PR-25")
    assert score_run([row], pilot[1], [first])["adjudicated"] is None
    second = first | {"reviewer": "second", "role": "second"}
    assert score_run([row], pilot[1], [first, second])["adjudicated"]["counts"]["tn"] == 1


def test_t019_versions_are_recorded(offline):
    output, rows = offline
    metadata = json.loads((output / "run.json").read_text())
    assert {"dataset_version", "model", "model_configuration", "prompt_version", "review_schema_version",
            "evaluation_code_version", "matching_rules", "timestamp", "run_id", "git_commit",
            "dataset_manifest_sha256", "scenario_order", "order_seed"} <= metadata.keys()
    for row in rows:
        for key in ("dataset_version", "model", "prompt_version", "review_schema_version", "run_id"):
            assert row[key] == metadata[key]


def test_t020_mock_results_repeat(offline, pilot, tmp_path):
    second = runner.run(tmp_path / "second", *pilot)

    def stable(rows):
        return [{key: value for key, value in row.items() if key not in {"run_id", "duration_ms", "timing_ms"}}
                for row in rows]

    assert stable(offline[1]) == stable(second)


def test_t021_artifacts_and_logs_are_safe(offline, pilot, metadata, caplog, tmp_path):
    scenario = pilot[1][0]
    invalid_body = "Bearer fabricated-response-material"
    transport = httpx.MockTransport(lambda _: httpx.Response(200, text=invalid_body))
    result = runner.evaluate(scenario, scenario.fixture, metadata, runner.MOCK_SETTINGS,
                             transport, lambda: None, labels(pilot))
    runner.write_json(tmp_path / "failed.json", result)
    assert result["error_category"] == "output"
    for path in [*offline[0].glob("*.json"), tmp_path / "failed.json"]:
        content = path.read_text()
        assert all(marker not in content for marker in
                   (invalid_body, "synthetic-offline-only", "fixture:invalid:demo", "output_text"))
    assert invalid_body not in caplog.text


def test_t022_no_production_persistence(pilot, tmp_path, monkeypatch):
    from app.database import engine
    from app.reviews.tasks import review_pull_request

    def forbidden(*_args, **_kwargs):
        pytest.fail("Production persistence or queue accessed")

    monkeypatch.setattr(engine, "connect", forbidden)
    monkeypatch.setattr(review_pull_request, "delay", forbidden)
    runner.run(tmp_path / "isolated", *pilot)


def test_t023_quality_never_fabricated(offline):
    score = json.loads((offline[0] / "scorecard.json").read_text())
    assert score["quality_measurement"] == "mock_only"
    assert score["real_model_quality"] == "Not Measured"
    assert score["adjudicated"] is None


def test_t024_corrected_counterparts(pilot, metadata):
    for scenario in pilot[1][:18]:
        fixed = scenario.counterpart()
        assert fixed.head == scenario.fixture.base
        assert fixed.commit_sha != scenario.fixture.commit_sha
        _, locations = fixed.context()
        transport = runner.mock_transport(scenario, locations, labels(pilot), corrected=True)
        result = runner.evaluate(scenario, fixed, metadata, runner.MOCK_SETTINGS,
                                 transport, lambda: None, labels(pilot))
        assert result["status"] == "completed" and result["findings"] == []
        corrected_label = scenario.label | {"issue": None}
        assert score_scenario(result, corrected_label)["counts"]["tn"] == 1


def test_t025_comparability(offline, pilot):
    rows = offline[1]
    comparison = [row | {"review_configuration": "future-configuration"} for row in rows]
    assert {row["scenario_id"] for row in rows} == set(PILOT_IDS)
    assert score_run(rows, pilot[1]) == score_run(comparison, pilot[1])


def test_live_preflight_pins_scope_and_estimate(pilot, monkeypatch):
    monkeypatch.setenv("OPENAI_REVIEW_MODEL", "test-model")
    monkeypatch.setenv("AI_REVIEW_QUOTA_LIMIT", "30")
    args = SimpleNamespace(model="test-model", expected_count=25, run_id="test-plan", seed=11,
                           prices=[1.0, 2.0])
    settings, plan, confirmation = preflight(args, *pilot)
    assert not settings.api_key
    assert plan["model"] == "test-model" and plan["scenario_count"] == 25
    assert plan["quota_limit"] == 30 and plan["run_parallelism"] == 1
    assert plan["estimated_planning_cost_usd"] > 0 and confirmation == digest(plan)
    monkeypatch.setenv("AI_REVIEW_QUOTA_LIMIT", "1")
    with pytest.raises(ValueError, match="quota"):
        preflight(args, *pilot)


def test_live_admission_reuses_production_quota_and_prevents_replay(pilot, tmp_path, monkeypatch):
    monkeypatch.setenv("AI_REVIEW_QUOTA_LIMIT", "1")
    state = tmp_path / "ledger"
    with live_admission("first", state=state) as ledger:
        with pytest.raises(ValueError, match="admission lock"):
            with live_admission("parallel", state=state):
                pytest.fail("Concurrent evaluation was admitted")
        with ledger.admission("first", pilot[1][0]) as admit:
            admit()
        with ledger.admission("first", pilot[1][0]) as admit:
            with pytest.raises(ReviewProcessingError) as exc:
                admit()
            assert exc.value.code == "attempt"
        with Session(ledger.engine) as db:
            assert db.scalars(select(AIReviewAttempt)).one().released_at is not None
    with live_admission("second", state=state) as ledger:
        with ledger.admission("second", pilot[1][1]) as admit:
            with pytest.raises(ReviewProcessingError) as exc:
                admit()
            assert exc.value.code == "quota"
    with pytest.raises(FileExistsError):
        with live_admission("first", state=state):
            pytest.fail("Replay was admitted")


def test_live_wiring_preserves_usage_without_sending_http(pilot, metadata, tmp_path, monkeypatch):
    scenario = pilot[1][0]
    settings = runner.MOCK_SETTINGS
    events = []

    def invoke(settings, context, transport, **callbacks):
        assert transport is None

        def respond(_request):
            response = runner.mock_response(scenario.fixture.commit_sha, [
                runner.current_mock_finding(scenario, scenario.fixture.context()[1]),
            ])
            body = response.json() | {"usage": {"input_tokens": 20, "output_tokens": 5, "ignored": "unsafe"}}
            return httpx.Response(200, json=body)

        return request_review(settings, context, httpx.MockTransport(respond), **callbacks)

    monkeypatch.setattr(runner, "request_review", invoke)
    with live_admission("wire-test", state=tmp_path / "ledger") as ledger:
        with ledger.admission("wire-test", scenario) as admit:
            def authorize():
                admit()
                events.append("admitted")

            live_metadata = runner.version_info(pilot[0], settings, "real") | {"run_id": metadata["run_id"]}
            result = runner.evaluate(scenario, scenario.fixture, live_metadata, settings,
                                     None, authorize, labels(pilot), prices=[1, 2])
    assert events == ["admitted"]
    assert result["status"] == "completed"
    assert result["token_usage"] == {"input_tokens": 20, "output_tokens": 5}
    assert result["estimated_cost_usd"] == 30 / 1_000_000
    assert result["measured_cost_usd"] is None


def test_test_gap_can_be_grounded_in_changed_test(pilot):
    scenario = pilot[1][18]
    finding = findings_for(scenario) | {
        "file_path": "pricing/test_discount.py", "start_line": 6, "end_line": 7,
    }
    assert automatic_match(finding, scenario.label)


def test_score_cli_binds_votes_to_result_digest(offline, tmp_path, monkeypatch, cli_environment):
    directory, rows = offline
    output = tmp_path / "reviewed.json"
    votes = tmp_path / "votes.json"
    review = {"run_id": rows[0]["run_id"], "results_sha256": digest(rows), "reviews": []}
    votes.write_text(json.dumps(review | {"results_sha256": "stale"}))
    monkeypatch.setattr("sys.argv", ["evaluation", "score", "--run-directory", str(directory),
                                    "--adjudication", str(votes), "--output", str(output)])
    with pytest.raises(SystemExit) as exc:
        __main__.main()
    assert exc.value.code == 1 and not output.exists()
    votes.write_text(json.dumps(review))
    assert __main__.main() == 0
    score = json.loads(output.read_text())
    assert score["real_model_quality"] == "Not Measured"
    assert score["provisional"]["counts"]["tp"] == 20
    assert score["adjudicated"] is None
