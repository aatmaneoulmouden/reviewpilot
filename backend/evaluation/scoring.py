"""Deterministic pilot matching, metrics and optional reviewer adjudication."""

from collections import Counter, defaultdict
from datetime import datetime
import re
from statistics import mean, median

MATCHING_VERSION = "pilot-matching-v1"


def normalize(text):
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def compatible_location(finding, label):
    regions = [{"file": label["affected_file"], "region": label["region"]}, *label.get("alternate_regions", [])]
    return any(finding["file_path"] == item["file"]
               and finding["start_line"] <= item["region"][1]
               and item["region"][0] <= finding["end_line"] for item in regions)


def automatic_match(finding, label):
    issue = label["issue"]
    if not issue or not compatible_location(finding, label):
        return False
    evidence = finding.get("evidence")
    # The current contract's broad category cannot match the pilot's issue-specific labels.
    text = normalize(f"{finding['title']} {evidence or finding['explanation']}")
    issue_description = text if evidence else normalize(finding["category"])
    return (
        any(f" {normalize(alias)} " in f" {issue_description} " for alias in [issue["category"], *issue["aliases"]])
        and all(any(normalize(term) in text for term in alternatives) for alternatives in issue["evidence_terms"])
    )


def exact_duplicate(finding, previous):
    return (finding["file_path"] == previous["file_path"]
            and finding["start_line"] <= previous["end_line"]
            and previous["start_line"] <= finding["end_line"]
            and all(normalize(finding[key]) == normalize(previous[key])
                    for key in ("category", "title", "explanation")))


def decisions_for(result, label, adjudication):
    """Resolve two independent votes or a third deciding vote for each finding."""
    decisions = {}
    agreements = []
    targets = list(enumerate(result["findings"])) or [(None, None)]
    for index, finding in targets:
        reviews = adjudication.get((result["scenario_id"], index), [])
        by_role = {}
        for review in reviews:
            role = review["role"]
            reviewer = review["reviewer"]
            timestamp = datetime.fromisoformat(review["timestamp"])
            decision = review["decision"]
            target = review.get("target")
            if (role not in {"first", "second", "adjudicator"} or role in by_role
                    or not reviewer.strip() or not review["rationale"].strip() or timestamp.tzinfo is None
                    or any(other[0] == reviewer for other in by_role.values())):
                raise ValueError("Invalid or non-independent review")
            if index is None:
                valid = decision == "confirm_empty" and target is None
            elif decision == "match":
                valid = (label["issue"] and target == label["issue"]["id"]
                         and compatible_location(finding, label))
            elif decision == "duplicate":
                valid = type(target) is int and 0 <= target < index
            else:
                valid = decision == "false_positive" and target is None
            if not valid:
                raise ValueError("Invalid adjudication decision")
            by_role[role] = (reviewer, (decision, target))
        if {"first", "second"} <= by_role.keys():
            first, second = by_role["first"][1], by_role["second"][1]
            agreements.append(first == second)
            if first == second:
                if "adjudicator" in by_role:
                    raise ValueError("Adjudicator requires conflicting votes")
                decisions[index] = first
            elif "adjudicator" in by_role:
                decisions[index] = by_role["adjudicator"][1]
        elif "adjudicator" in by_role:
            raise ValueError("Adjudicator requires two independent votes")
    return decisions, agreements


def score_scenario(result, label, decisions=None):
    issue = label["issue"]
    counts = dict(tp=0, fp=0, fn=0, tn=0)
    outcomes = []
    findings = result["findings"]
    for index, finding in enumerate(findings):
        if decisions is not None:
            decision, target = decisions[index]
            duplicate = target if decision == "duplicate" else None
            match = decision == "match"
        else:
            duplicate = next((i for i, previous in enumerate(findings[:index])
                              if exact_duplicate(finding, previous)), None)
            match = automatic_match(finding, label)
        if duplicate is not None:
            outcome = {"status": "duplicate", "duplicate_of": duplicate}
        elif match and counts["tp"]:
            original = next(i for i, item in enumerate(outcomes) if item["status"] == "tp")
            outcome = {"status": "duplicate", "duplicate_of": original}
        elif match:
            counts["tp"] += 1
            outcome = {"status": "tp", "issue": issue["id"]}
        else:
            counts["fp"] += 1
            outcome = {"status": "fp"}
        outcomes.append(outcome)
    counts["fn"] = int(bool(issue) and not counts["tp"])
    counts["tn"] = int(issue is None and not counts["fp"])
    return {"counts": counts, "outcomes": outcomes}


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def negative_unit_fpr(false_alarms, true_negatives):
    return ratio(false_alarms, false_alarms + true_negatives)


def metrics(counts, completed, negative_cases):
    tp, fp, fn, clean_tn = (counts[key] for key in ("tp", "fp", "fn", "tn"))
    return {
        "precision": ratio(tp, tp + fp),
        "recall": ratio(tp, tp + fn),
        "false_positive_rate": None,  # The pilot has no enumerated finding-level negative units.
        "clean_pr_false_alarm_rate": negative_unit_fpr(negative_cases - clean_tn, clean_tn),
        "false_discovery_rate": ratio(fp, tp + fp),
        "f1": ratio(2 * tp, 2 * tp + fp + fn),
        "accuracy": None,  # Finding and clean-PR counts use different units.
        "false_findings_per_pr": ratio(fp, completed),
    }


def aggregate(rows):
    counts = {key: sum(score["counts"][key] for _, _, score in rows) for key in ("tp", "fp", "fn", "tn")}
    negatives = sum(label["issue"] is None for _, label, _ in rows)
    high = [score for _, label, score in rows
            if label["issue"] and label["issue"]["severity"] in {"High", "Critical"}]
    clean_fp = sum(score["counts"]["fp"] for _, label, score in rows if label["issue"] is None)
    prediction_count = sum(len(result["findings"]) for result, _, _ in rows)
    duplicates = sum(item["status"] == "duplicate" for _, _, score in rows for item in score["outcomes"])
    return {
        "scored_prs": len(rows), "negative_cases": negatives,
        "counts": counts, **metrics(counts, len(rows), negatives),
        "findings_per_pr": ratio(prediction_count, len(rows)),
        "duplicates": duplicates,
        "duplicate_rate": ratio(duplicates, prediction_count),
        "false_findings_per_clean_pr": ratio(clean_fp, negatives),
        "missed_issue_ids": [label["issue"]["id"] for _, label, score in rows if score["counts"]["fn"]],
        "high_severity_expected": len(high),
        "high_severity_recall": ratio(sum(score["counts"]["tp"] for score in high), len(high)),
        "scenarios": {result["scenario_id"]: score for result, _, score in rows},
    }


def scorecard(rows, scenarios):
    overall = aggregate(rows)
    overall["segments"] = {}
    for dimension in ("category", "language", "size"):
        groups = defaultdict(list)
        for row in rows:
            key = (size_band(row[0].get("input_size")) if dimension == "size" else
                   scenarios[row[0]["scenario_id"]].entry[dimension])
            groups[key].append(row)
        overall["segments"][dimension] = {
            name: {key: value for key, value in aggregate(group).items() if key != "scenarios"}
            for name, group in sorted(groups.items())
        }
    overall["macro_by_category"] = {}
    for metric in ("precision", "recall", "f1"):
        values = [group[metric] for group in overall["segments"]["category"].values()
                  if group[metric] is not None]
        overall["macro_by_category"][metric] = mean(values) if values else None
    return overall


def size_band(size):
    """Reuse the proposed REQ-003 base-context byte and changed-file bands."""
    if size is None:
        return "unknown"
    for name, byte_limit, file_limit in (("small", 8000, 5), ("medium", 40000, 20), ("large", 80000, 40)):
        if size["bytes"] <= byte_limit and size["files"] <= file_limit:
            return name
    return "outside_bands"


def score_run(results, scenarios, adjudication=()):
    by_id = {scenario.id: scenario for scenario in scenarios}
    votes = defaultdict(list)
    for review in adjudication:
        index = review["finding_index"]
        if index is not None and type(index) is not int:
            raise ValueError("Invalid finding index")
        votes[(review["scenario_id"], index)].append(review)
    valid_keys = {(result["scenario_id"], index) for result in results if result["status"] == "completed"
                  for index in (list(range(len(result["findings"]))) or [None])}
    if votes.keys() - valid_keys:
        raise ValueError("Review references a missing finding")
    provisional, resolved, agreements = [], [], []
    finding_count = resolved_count = 0
    empty_confirmed = 0
    for result in results:
        if result["status"] != "completed":
            continue
        label = by_id[result["scenario_id"]].label
        provisional.append((result, label, score_scenario(result, label)))
        decisions, scenario_agreements = decisions_for(result, label, votes)
        finding_count += len(result["findings"])
        if result["findings"]:
            resolved_count += len(decisions)
            agreements.extend(scenario_agreements)
        else:
            empty_confirmed += int(None in decisions)
        if len(decisions) == max(1, len(result["findings"])):
            resolved.append((result, label, score_scenario(result, label, decisions)))
    tokens = [row["token_usage"] for row in results if row["token_usage"] is not None]
    costs = [row["estimated_cost_usd"] for row in results if row["estimated_cost_usd"] is not None]
    return {
        "provisional": scorecard(provisional, by_id),
        "adjudicated": scorecard(resolved, by_id) if votes and len(resolved) == len(results) else None,
        "human_review": {"findings": finding_count, "resolved": resolved_count,
                         "paired_votes": len(agreements), "empty_scenarios_confirmed": empty_confirmed,
                         "agreement": ratio(sum(agreements), len(agreements)),
                         "adjudication_rate": ratio(resolved_count, finding_count) if votes else None},
        "execution": {"attempted_prs": len(results), "completed_prs": len(provisional),
                      "errors": dict(Counter(row["error_category"] for row in results if row["error_category"])),
                      "schema_pass_rate": ratio(sum(row["schema_validation"] == "passed" for row in results), len(results)),
                      "screening_passes": sum(row["security_screening"] == "passed" for row in results),
                      "median_duration_ms": median(row["duration_ms"] for row in results) if results else None,
                      "token_usage_sample": len(tokens),
                      "input_tokens": sum(item["input_tokens"] for item in tokens) if tokens else None,
                      "output_tokens": sum(item["output_tokens"] for item in tokens) if tokens else None,
                      "estimated_cost_sample": len(costs),
                      "mean_estimated_cost_usd": mean(costs) if costs else None},
    }
