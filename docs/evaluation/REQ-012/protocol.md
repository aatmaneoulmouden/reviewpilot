# REQ-012 evaluation protocol

## Inventory and frozen inputs

No applicable `AGENTS.md` was found. The [original requirements](../../project_requirements.pdf), [backlog](../../requirements/REQ-001-implementation-backlog.md), [architecture](../../architecture.md), REQ-002–011 implementation and verification reports and SEC-002–005 reports describe the target and prior evidence. The [pilot manifest](../../../backend/evaluation/datasets/pilot-v1/manifest.json), [evaluation tooling](../../../backend/evaluation/README.md) and [archived baseline](../REQ-002-baseline-report.md) are the benchmark sources. Backend pytest and frontend Node component tests are present. The checked-in workflows directory contains a placeholder.

The loader verifies the pinned base, overlays, reconstructed heads and label digest, exact composition and valid changed-file label locations. The SHA-shaped identifiers are content-derived. Neutral metadata, base/head identity and patches form the shared input. Scope and label-phrase checks run before retrieval and again at the screened provider boundary. Offline scripted responses consult evaluator labels to construct test outputs locally. A live evaluation sends only the screened review input. Keep scorecards and labels outside the review pipeline. The benchmark fixtures and original baseline are frozen.

## Modes and execution

| Mode | Supplemental context | Validation after model output |
| --- | --- | --- |
| A | Disabled | Disabled |
| B | Approved retrieval rules on the synthetic snapshot | Disabled |
| C | Disabled | Approved independent executor, when available |
| D | Same as B | Same as C |

Run from `backend/` with its virtual environment.

```sh
.venv/bin/python -m evaluation validate
.venv/bin/python -m evaluation compare --output /tmp/reviewpilot-new-comparison
.venv/bin/python -m pytest -q tests/test_evaluation.py tests/test_acceptance_evaluation.py
```

The comparison uses three shuffled orders starting at seed 2. Within each repeat the order and frozen diff digests match across modes. Use the same model identifier, schema v2 and model settings for real runs. The actual context variant adds trusted context-handling instructions and uses the diff prompt when retrieval yields no supplemental items. Record the effective prompt per case, context settings, policy, tool pins and evaluator digest. The current provider executor admission returns unavailable. The offline comparison records this as an attempted stage. The live command rejects validation-enabled execution before reading a credential if the approved executor is absent.

No approved count of nondeterministic repeats was found. Three paired repeats are **Proposed** for the pilot. Run A–D within each repeat using counterbalanced mode order for live testing. Evaluate the separate untouched holdout once the comparison and release gates are frozen. There is no independent holdout in the repository. Corrected counterparts derive from pilot inputs and remain supplementary controls. Approval is required for a separately sourced, authorized holdout of previously reviewed PRs or a documented synthetic substitute. Freeze and check disjoint source lineage, content hashes and labels before use. Keep holdout labels evaluator-only.

At one provider request per case and no automatic retry, three full live repeats require at most 300 pilot calls and 1,800,000 output tokens at the current 6,000-token cap. Holdout calls are additional and depend on the approved design. For each mode and seed, generate the existing key-free `evaluation plan` using the exact approved model, prices, `--expected-count 25`, order and retrieval options, and `--validation` for C/D. Sum the quoted allowances across runs and set a dedicated provider project spend limit before authorizing any real call. No model or applicable price schedule was approved for this run, so a USD budget remains pending. Pricing from list rates is an estimate. Provider invoice attribution is required for a billed-cost claim. Plans are bound to an explicit digest and unique run ID with a separate quota ledger.

## Matching and metrics

Ground truth uses issue ID, root cause, category, evidence and affected new-side region. A provisional match requires compatible location and issue evidence. Exact repeats and multiple matches for one issue are consolidated. Two independent reviewers label and then match findings, record rationale and confirm empty outputs. A third resolves disagreements. Bind votes to the ordered result digest using [the existing score command](../../../backend/evaluation/README.md). A dismissal is a disposition and requires independent adjudication before it can count as a false positive.

Measure raw findings after schema, screening and location checks and before exact deduplication. Published candidates apply product deduplication. Validation adds independent assessments without changing the finding set. Review prioritization and triage outcomes require a predeclared inclusion policy and measured reviewer dispositions/time. Report completed-case metrics with failed-case counts, micro totals, unweighted macro category means over defined metrics, and size/language/severity segments. Report clean PRs with unsupported findings over completed clean PRs. Finding-level FPR and accuracy require a coherent set of enumerated negatives and remain undefined for this dataset. Preserve the historical artifact and disregard its mixed-unit FPR/accuracy for acceptance.

Report per-run means, ranges and sample standard deviation across repeats. For approved live comparisons, resample case IDs jointly across all modes and repeats, use 95% paired bootstrap intervals for delta statistics, and disclose the small number of clean and high-severity cases. A deterministic scripted repeat has no evidentiary value for model variability. Treat treatment effects as unavailable unless measured against real responses. Record validation yield as supported applicable findings over applicable findings with executed tools, along with incomplete jobs and statuses. Report reviewer burden as false findings per review, timed triage and disposition rates where measured.

## Measurement boundaries

Use REQ-003's proposed 8,000-byte/5-file, 40,000-byte/20-file and 80,000-byte/40-file cumulative cutoffs on base serialized review context. Crossing either bound moves a case into the next band. Use nearest-rank p50, p90, p95 and maximum with sample counts. Evaluation timings are local and separate from webhook client latency, admission-to-claim, processing and persistence measured in the service harness. The provider boundary starts after local admission and includes transport and response parsing. Context and validation timings represent their observed outcomes. Missing samples remain null.

Use the review UUID to join sanitized webhook response-ready and provider-boundary events with existing review status/stage timestamps, attempt reservations, version rows, tool audit events and notification outbox outcomes. Route duration ends before response transmission. Ingress early-reject, exact enqueue time and join coverage vary by path. Keep provider-reported token counts distinct from usage unknown after admission and amounts billed. Observe log access and retention under REQ-010.
