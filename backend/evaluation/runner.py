"""Offline transport, bounded provider invocation, and safe run artifacts."""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
from random import Random
import subprocess
from time import perf_counter
from uuid import NAMESPACE_URL, uuid4, uuid5

import httpx

from app.config import ReviewAISettings
from app.reviews.provider import (
    INSTRUCTIONS, LEGACY_INSTRUCTIONS, LEGACY_REPOSITORY_INSTRUCTIONS, MAX_OUTPUT_TOKENS,
    REPOSITORY_INSTRUCTIONS, request_review,
)
from app.reviews.results import ReviewOutput, ReviewOutputV2, ReviewProcessingError
from app.reviews.service import validate_review_locations
from app.security.screening import ScreeningError, screen_model
from app.validation.contracts import SnapshotIdentity
from app.validation.policy import TOOLS
from app.validation.service import assess, run_validation

from evaluation.dataset import check_isolation, digest
from evaluation.scoring import MATCHING_VERSION, score_run
from evaluation.snapshot import SETTINGS as CONTEXT_SETTINGS, PilotSnapshot, pilot_context

ROOT = Path(__file__).resolve().parents[1]
CONFIGURATION = "diff-only"
RESULT_SCHEMA = 1
MOCK_SETTINGS = ReviewAISettings("synthetic-offline-only", "scripted-fixture-v1")


@dataclass
class Result:
    run_id: str
    scenario_id: str
    dataset_version: str
    model: str
    prompt_version: str
    review_configuration: str
    review_schema_version: str
    mode: str
    status: str = "failed"
    findings: list[dict] = field(default_factory=list)
    duration_ms: float = 0
    token_usage: dict[str, int] | None = None
    estimated_cost_usd: float | None = None
    measured_cost_usd: float | None = None
    security_screening: str = "not_run"
    schema_validation: str = "not_run"
    error_category: str | None = None


def version_info(manifest, settings, mode, configuration=CONFIGURATION, *, contract=None, validation=False):
    contract = contract or ("legacy" if mode == "offline" and not validation else "current")
    if contract not in {"legacy", "current"} or (contract == "legacy" and (mode != "offline" or validation)):
        raise ValueError("The legacy contract is available only for offline evaluation")
    if contract == "legacy":
        diff_prompt, repository_prompt, output_type = LEGACY_INSTRUCTIONS, LEGACY_REPOSITORY_INSTRUCTIONS, ReviewOutput
    else:
        diff_prompt, repository_prompt, output_type = INSTRUCTIONS, REPOSITORY_INSTRUCTIONS, ReviewOutputV2
    paths = sorted(Path(__file__).parent.glob("*.py"))
    paths.extend(sorted((ROOT / "app" / "validation").glob("*.py")))
    paths.extend(ROOT / "app" / path for path in (
        "reviews/provider.py", "reviews/results.py", "reviews/service.py", "reviews/quotas.py",
        "reviews/repository_context.py", "reviews/references.py", "security/screening.py", "config.py", "models/common.py",
    ))
    return {
        "dataset": manifest["dataset"],
        "dataset_version": manifest["version"],
        "dataset_manifest_sha256": digest(manifest),
        "evaluation_schema": RESULT_SCHEMA,
        "evaluation_code_version": digest({
            str(path.relative_to(ROOT)): path.read_text(encoding="utf-8") for path in paths
        }),
        "git_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "matching_rules": MATCHING_VERSION,
        "review_configuration": configuration,
        "finding_contract": contract,
        "validation_enabled": validation,
        "validation_policy": "python-changed-v1" if validation else None,
        "validation_tool_versions": {tool.id: tool.version for tool in TOOLS.values()} if validation else {},
        "prompt_version": digest(repository_prompt if configuration == "repository-aware" else diff_prompt),
        **({"repository_context_settings": json.loads(json.dumps(asdict(CONTEXT_SETTINGS))),
            "fallback_prompt_version": digest(diff_prompt)} if configuration == "repository-aware" else {}),
        "review_schema_version": digest(output_type.model_json_schema()),
        "model": settings.model,
        "model_configuration": {"timeout_seconds": settings.timeout_seconds,
                                "max_output_tokens": MAX_OUTPUT_TOKENS, "store": False,
                                "temperature": None, "tools": []},
        "mode": mode,
    }


def mock_finding(scenario, locations):
    label = scenario.label
    issue = label["issue"]
    path = label["affected_file"]
    start, end = label["region"]
    if start not in locations[path]:
        start = end = min(locations[path])
    return {
        "category": issue["category"] if issue else "Behavior regression",
        "severity": "High" if issue and issue["severity"] == "Critical" else issue["severity"] if issue else "Low",
        "file_path": path, "start_line": start, "end_line": end,
        "title": issue["category"] if issue else "Whitespace handling changed",
        "explanation": (label["evidence"] + " " + " ".join(group[0] for group in issue["evidence_terms"])
                        if issue else "The renamed arguments no longer have whitespace trimmed."),
        "recommended_action": "Inspect the changed behavior.", "confidence": 0.8,
    }


def current_mock_finding(scenario, locations):
    finding = mock_finding(scenario, locations)
    number = int(scenario.id.removeprefix("PR-"))
    category = ("Security" if 6 <= number <= 10 else "Reliability" if 11 <= number <= 15
                else "Test Adequacy" if scenario.entry["category"] == "test_gap" else "Correctness")
    return finding | {"category": category, "evidence": finding["explanation"],
                      "impact": "The changed behavior may violate the expected contract."}


def mock_transport(scenario, locations, labels, *, corrected=False, allow_supplemental=False):
    """Script a hit, duplicate, miss and false alarm using a local HTTP response."""
    def respond(request):
        payload = json.loads(request.content)
        context = payload["input"]
        check_isolation(context, labels, allow_supplemental=allow_supplemental)
        findings = []
        if not corrected and scenario.id not in {"PR-02", "PR-23", "PR-24", "PR-25"}:
            schema = payload["text"]["format"]["schema"]
            build_finding = current_mock_finding if "FindingResultV2" in schema["$defs"] else mock_finding
            findings.append(build_finding(scenario, locations))
            if scenario.id == "PR-01":
                findings.append(findings[0])
        return mock_response(json.loads(context)["commit_sha"], findings)

    return httpx.MockTransport(respond)


def mock_response(commit_sha, findings):
    return httpx.Response(200, json={
        "id": "resp_synthetic", "status": "completed",
        "output": [{"type": "message", "status": "completed", "content": [
            {"type": "output_text", "text": json.dumps({
                "commit_sha": commit_sha, "summary": "Scripted offline review.", "findings": findings,
            })},
        ]}],
    })


def evaluate(scenario, fixture, metadata, settings, transport, authorize, labels, prices=None):
    if metadata["mode"] == "offline" and not isinstance(transport, httpx.MockTransport):
        raise ValueError("Offline evaluation requires a local mock transport")
    result = Result(
        metadata["run_id"], scenario.id, metadata["dataset_version"], settings.model,
        metadata["prompt_version"], metadata["review_configuration"], metadata["review_schema_version"],
        metadata["mode"],
    )
    start = perf_counter()
    context, locations = fixture.context()
    check_isolation(context, labels)
    context_started = perf_counter()
    supplemental = pilot_context(fixture, scenario.id) if result.review_configuration == "repository-aware" else None
    context_ms = elapsed_ms(context_started) if supplemental is not None else None
    legacy = metadata.get("finding_contract") == "legacy" and metadata["mode"] == "offline"
    invocation_started = None
    provider_ms = None
    locations_validated = False
    raw_findings = None
    validation = {"status": "disabled", "duration_ms": None, "assessments": [], "tools": []}
    if metadata.get("validation_enabled"):
        validation["status"] = "not_run"

    def before_send():
        nonlocal invocation_started
        result.security_screening = "input_passed"
        authorize()
        invocation_started = perf_counter()

    def record_usage(usage):
        result.token_usage = usage
        if prices is not None:
            result.estimated_cost_usd = (
                usage["input_tokens"] * prices[0] + usage["output_tokens"] * prices[1]
            ) / 1_000_000

    try:
        output, _ = request_review(settings, context, transport, before_send=before_send,
                                   record_usage=record_usage if metadata["mode"] == "real" else None,
                                   supplemental=supplemental,
                                   legacy_evaluation=legacy,
                                   validate_input=lambda value: check_isolation(
                                       value, labels, allow_supplemental=supplemental is not None))
        provider_ms = elapsed_ms(invocation_started)
        result.schema_validation = "passed"
        output = screen_model(output)
        result.security_screening = "passed"
        validate_review_locations(output, fixture.commit_sha, locations)
        locations_validated = True
        raw_findings = [finding.model_dump(mode="json") for finding in output.findings]
        if isinstance(output, ReviewOutputV2):
            output = output.without_duplicates()
        result.findings = [finding.model_dump(mode="json") for finding in output.findings]
        if metadata.get("validation_enabled"):
            validation = evaluate_validation(fixture, locations, output.findings, metadata["run_id"], scenario.id)
        result.status = "completed"
    except ReviewProcessingError as exc:
        result.error_category = exc.code
        if exc.code == "output":
            result.schema_validation = "failed" if result.schema_validation == "not_run" else "passed"
        if exc.code == "screening":
            result.security_screening = "failed"
    except ScreeningError:
        result.error_category = "screening"
        result.security_screening = "failed"
    result.duration_ms = round((perf_counter() - start) * 1000, 3)
    row = asdict(result)
    row.update(
        snapshot={"base_sha": fixture.base_sha, "head_sha": fixture.commit_sha,
                  "diff_input_sha256": digest(json.loads(context))},
        input_size={"bytes": len(context.encode()), "files": len(locations)},
        timing_ms={"context": context_ms, "provider_boundary": provider_ms if provider_ms is not None
                   else elapsed_ms(invocation_started)},
        immutable_locations_validated=locations_validated,
        raw_findings=raw_findings,
        validation=validation,
        usage_status=("mock" if metadata["mode"] == "offline" else
                      "provider_reported" if result.token_usage is not None else
                      "unknown_after_admission" if invocation_started is not None else "not_admitted"),
    )
    if supplemental is not None:
        row["repository_context"] = supplemental.provenance().model_dump(mode="json")
        if not supplemental.items:
            row["prompt_version"] = metadata["fallback_prompt_version"]
    return row


def elapsed_ms(start):
    return round((perf_counter() - start) * 1000, 3) if start is not None else None


def evaluate_validation(fixture, locations, findings, run_id, scenario_id):
    started = perf_counter()
    identity = SnapshotIdentity(
        review_id=uuid5(NAMESPACE_URL, f"reviewpilot-evaluation/{run_id}/{scenario_id}"),
        repository_id=1, commit_sha=fixture.commit_sha, base_sha=fixture.base_sha,
    )
    execution = run_validation(
        identity, PilotSnapshot(fixture), {path for path, lines in locations.items() if lines},
        lambda: ("synthetic/pilot", ""), enabled=True,
    )
    return {
        "status": execution.status, "reason": execution.reason, "duration_ms": elapsed_ms(started),
        "preparation_ms": execution.preparation_ms,
        "assessments": [assess(execution, finding).model_dump(mode="json") for finding in findings],
        "tools": [tool.model_dump(mode="json") for tool in execution.runs],
    }


def write_json(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")


def run(output, manifest, scenarios, *, seed=2, settings=MOCK_SETTINGS, live=None, plan=None,
        configuration=CONFIGURATION, contract=None, validation=False):
    mode = "offline" if live is None else "real"
    metadata = version_info(manifest, settings, mode, configuration, contract=contract, validation=validation)
    if plan is not None and any(plan.get(key) != value for key, value in metadata.items()):
        raise ValueError("Live plan no longer matches evaluator version")
    ordered = list(scenarios)
    Random(seed).shuffle(ordered)
    metadata.update(
        run_id=str(uuid4()) if live is None else plan["run_id"],
        timestamp=datetime.now(timezone.utc).isoformat(),
        order_seed=seed,
        scenario_order=[scenario.id for scenario in ordered],
        quality_measurement="mock_only" if live is None else "real_model_provisional",
    )
    if plan is not None:
        metadata["approved_plan"] = plan
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    write_json(output / "run.json", metadata)
    labels = {scenario.id: scenario.label for scenario in scenarios}
    rows = []
    for scenario in ordered:
        if live is None:
            _, locations = scenario.fixture.context()
            transport = mock_transport(scenario, locations, labels,
                                       allow_supplemental=configuration == "repository-aware")
            result = evaluate(scenario, scenario.fixture, metadata, settings, transport, lambda: None, labels)
        else:
            with live.admission(metadata["run_id"], scenario) as authorize:
                result = evaluate(scenario, scenario.fixture, metadata, settings, None, authorize, labels,
                                  plan["prices_usd_per_million"])
        write_json(output / f"{scenario.id}.json", result)
        rows.append(result)
    write_json(output / "scorecard.json", {
        "run_id": metadata["run_id"], "results_sha256": digest(rows),
        "quality_measurement": metadata["quality_measurement"],
        "real_model_quality": "Not Measured" if live is None else "Provisional",
        **score_run(rows, scenarios),
    })
    return rows
