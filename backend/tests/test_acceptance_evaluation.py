from evaluation.comparison import comparison_run, distribution, repeat_summary
from evaluation.dataset import load_dataset, load_json
from evaluation.scoring import negative_unit_fpr, size_band


def test_defined_negative_units_and_percentiles():
    assert negative_unit_fpr(2, 8) == .2
    assert negative_unit_fpr(0, 0) is None
    assert distribution([30, None, 10, 20]) == {"n": 3, "p50": 20, "p90": 30, "p95": 30, "max": 30}
    assert distribution([None])["p95"] is None
    assert repeat_summary([1, 3, None])["mean"] == 2
    assert repeat_summary([.8, .8])["sample_sd"] == 0
    assert repeat_summary([None])["mean"] is None


def test_size_bands_use_bytes_and_file_count():
    assert size_band({"bytes": 8000, "files": 5}) == "small"
    assert size_band({"bytes": 8000, "files": 6}) == "medium"
    assert size_band({"bytes": 40001, "files": 1}) == "large"
    assert size_band({"bytes": 80001, "files": 1}) == "outside_bands"
    assert size_band(None) == "unknown"


def test_four_mode_comparison_matches_frozen_inputs(tmp_path):
    manifest, scenarios = load_dataset()
    output = tmp_path / "comparison"
    report = comparison_run(output, manifest, scenarios, seeds=(2, 3))
    assert report == load_json(output / "comparison.json")
    assert report["evidence_class"] == "scripted_only"
    assert report["holdout"] is report["live_quality"] is report["actual_billed_cost"] is None
    assert len(report["snapshot_inputs"]) == len(scenarios) == 25
    assert len(report["runs"]) == 8
    for record in report["runs"]:
        mode = record["experiment_mode"]
        directory = output / f'{mode}-{record["seed"]}'
        metadata = load_json(directory / "run.json")
        example = load_json(directory / "PR-01.json")
        raw, published = record["raw"], record["published"]
        assert metadata["validation_enabled"] == (mode in "CD")
        assert ("repository_context" in example) == (mode in "BD")
        assert example["snapshot"] == report["snapshot_inputs"]["PR-01"]
        assert record["schema_and_locations"] == 25
        assert raw["duplicates"] == 1 and published["duplicates"] == 0
        assert raw["counts"] == {"tp": 20, "fp": 1, "fn": 1, "tn": 3}
        assert raw["false_positive_rate"] is None
        assert raw["clean_pr_false_alarm_rate"] == .25
        assert record["validation_yield"] is None
        assert record["validation_stage_statuses"] == {"unavailable" if mode in "CD" else "disabled": 25}
        assert example["usage_status"] == "mock" and example["estimated_cost_usd"] is None
    assert len({row["run_id"] for row in report["runs"]}) == 8
    assert report["repeat_summary"]["A"]["recall"]["sample_sd"] == 0
