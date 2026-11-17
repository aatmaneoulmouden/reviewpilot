"""Four-mode scripted comparison and evaluator-only scorecards."""

from collections import Counter, defaultdict
from math import ceil
from statistics import mean, stdev

from evaluation.dataset import digest
from evaluation.runner import run, write_json
from evaluation.scoring import ratio, score_run, size_band

MODES = {
    "A": ("diff-only", False),
    "B": ("repository-aware", False),
    "C": ("diff-only", True),
    "D": ("repository-aware", True),
}


def distribution(samples):
    values = sorted(value for value in samples if value is not None)
    return {"n": len(values), **{
        name: values[ceil(q * len(values)) - 1] if values else None
        for name, q in (("p50", .50), ("p90", .90), ("p95", .95), ("max", 1))
    }}


def repeat_summary(values):
    samples = [value for value in values if value is not None]
    return {
        "n": len(samples), "mean": mean(samples) if samples else None,
        "min": min(samples) if samples else None, "max": max(samples) if samples else None,
        "sample_sd": stdev(samples) if len(samples) > 1 else None,
    }


def comparison_run(output, manifest, scenarios, *, seeds):
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    snapshots = None
    records = []
    for seed in seeds:
        for mode, (configuration, validation) in MODES.items():
            directory = output / f"{mode}-{seed}"
            rows = run(directory, manifest, scenarios, seed=seed, configuration=configuration,
                       contract="current", validation=validation)
            current = {row["scenario_id"]: row["snapshot"] for row in rows}
            if snapshots is None:
                snapshots = current
            elif current != snapshots:
                raise ValueError("Base inputs changed across experiment runs")
            record = summarize(rows, scenarios)
            records.append({"experiment_mode": mode, "seed": seed, **record})

    outputs = ("precision", "recall", "f1", "high_severity_recall", "false_findings_per_pr")
    summary = {
        "evidence_class": "scripted_only",
        "holdout": None,
        "dataset_manifest_sha256": digest(manifest),
        "snapshot_inputs": snapshots,
        "runs": records,
        "repeat_summary": {
            mode: {key: repeat_summary([row["raw"][key] for row in records if row["experiment_mode"] == mode])
                   for key in outputs}
            for mode in MODES
        },
        "live_quality": None,
        "actual_billed_cost": None,
    }
    write_json(output / "comparison.json", summary)
    return summary


def summarize(rows, scenarios):
    published = score_run(rows, scenarios)
    raw = score_run([row | {"findings": row["raw_findings"] or []} for row in rows], scenarios)
    by_id = {scenario.id: scenario for scenario in scenarios}
    findings_by_case = {row["scenario_id"]: row["raw_findings"] for row in rows}
    matches = []
    for case, result in raw["provisional"]["scenarios"].items():
        issue = by_id[case].label["issue"]
        for index, outcome in enumerate(result["outcomes"]):
            matches.append({
                "case_id": case, "finding_index": index, "expected_issue_id": issue["id"] if issue else None,
                "finding_severity": findings_by_case[case][index]["severity"],
                "outcome": outcome, "adjudicated_result": None,
            })
        if result["counts"]["fn"] or result["counts"]["tn"]:
            matches.append({
                "case_id": case, "finding_index": None, "expected_issue_id": issue["id"] if issue else None,
                "expected_severity": issue["severity"] if issue else None,
                "outcome": {"status": "fn" if issue else "clean_pr_tn"}, "adjudicated_result": None,
            })
    assessment_counts = Counter(
        assessment["status"] for row in rows for assessment in row["validation"]["assessments"]
    )
    stage_statuses = Counter(row["validation"]["status"] for row in rows)
    executed = [row for row in rows if row["validation"]["tools"]]
    by_size = defaultdict(list)
    for row in rows:
        by_size[size_band(row["input_size"])].append(row)
    return {
        "run_id": rows[0]["run_id"], "results_sha256": digest(rows),
        "raw": raw["provisional"], "published": published["provisional"], "matches": matches,
        "execution": published["execution"],
        "schema_and_locations": sum(row["immutable_locations_validated"] for row in rows),
        "validation_stage_statuses": stage_statuses,
        "assessments": assessment_counts,
        "validation_yield": ratio(
            sum(item["status"] == "validated" for row in executed for item in row["validation"]["assessments"]),
            sum(bool(item["applicable_tools"]) for row in executed for item in row["validation"]["assessments"]),
        ),
        "latency_by_size_ms": {
            band: {
                "evaluator_total": distribution(row["duration_ms"] for row in group),
                "context": distribution(row["timing_ms"]["context"] for row in group),
                "provider_boundary": distribution(row["timing_ms"]["provider_boundary"] for row in group),
                "validation_stage": distribution(row["validation"]["duration_ms"] for row in group),
            }
            for band, group in sorted(by_size.items())
        },
    }
