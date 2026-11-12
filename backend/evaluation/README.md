# Controlled PR evaluation

Run these commands from `backend/` with its existing virtual environment.

```sh
.venv/bin/python -m evaluation validate
.venv/bin/python -m evaluation --output /tmp/reviewpilot-pilot-v1
.venv/bin/python -m pytest -q tests/test_evaluation.py
```

Choose a fresh output directory for each run. The CLI creates it exclusively and writes `run.json`, one `PR-NN.json` per evaluated scenario, and `scorecard.json`. Each completed scenario is checkpointed before the next starts. The default offline mode uses a local HTTP transport and a synthetic placeholder in memory. The saved [offline evidence](results/offline-pilot-v1.json) combines the run metadata, ordered scenario results and scorecard in one file.

## Frozen dataset

[pilot-v1](datasets/pilot-v1/manifest.json) contains one synthetic source tree stored as a path-to-text map and 25 independent file overlays. The evaluator canonicalizes each map as sorted, compact JSON and verifies its SHA-256 against the manifest. It overlays each case on the common base and derives a deterministic unified diff with three context lines. The first 40 hexadecimal characters of the corresponding snapshot digest serve as Git-shaped base and head identifiers. The snapshot and overlay hashes, schema version and label digest are pinned in the manifest. A post-publication change to the dataset requires a new version or documented amendment.

`fixtures/` contains the source snapshots. `ground_truth/` contains evaluator-only category, severity, rationale, location, context references, wording hints and acceptable remediation. Treat the manifest, results and adjudication as evaluator-only. The baseline passes neutral title and empty description, base and head IDs, and changed file patches to the production context builder. Companion files are available inside the frozen source tree for later experiments. Evaluator IDs and labels are excluded from the request. The loader and runner inspect the context for unexpected keys, evaluator markers and exact label phrases. The mock transport checks the screened request again.

For each seeded defect, `Scenario.counterpart()` reverses the overlay against the seeded head to create an actual correction diff. Counterparts are exercised offline as supplemental controls and omitted from the primary 25-case denominator. The fixture source is data for review and does not get imported or executed by the evaluator.

## Matching and adjudication

The versioned matcher requires an overlapping labeled new-side region, a recognized category and scenario-specific evidence terms in the title or explanation. Test-gap cases can also match on a labeled changed test region. Multiple matches for one issue count once. Equivalent reports with the same normalized category, title and explanation in overlapping ranges are consolidated. Reviewers can consolidate additional paraphrases. A failed evaluation contributes to execution statistics and has no quality classification. Clean controls with no unsupported finding count as true negatives. Undefined ratios are JSON `null`.

To review a run, copy its `run_id` and `results_sha256` from `scorecard.json`. Collect independent reviewer records in a separate evaluator-only JSON file. The following illustrates its shape.

```json
{
  "run_id": "<run ID>",
  "results_sha256": "<result digest>",
  "reviews": [
    {
      "scenario_id": "PR-01",
      "finding_index": 0,
      "reviewer": "reviewer-a",
      "role": "first",
      "decision": "match",
      "target": "PR-01/1",
      "rationale": "<reason grounded in the fixture and finding>",
      "timestamp": "2026-11-11T12:00:00-06:00"
    }
  ]
}
```

Use `first` and `second` with distinct reviewer IDs. A third reviewer with role `adjudicator` resolves a disagreement. A `match` targets the issue ID. A `false_positive` has no target. A `duplicate` targets an earlier zero-based finding index within the same scenario. For a zero-finding scenario, two reviewers use a null finding index and `confirm_empty` after checking the expected issue or clean control. Record a rationale and timezone-aware timestamp for each vote. Keep the review file as the audit record. The scorecard includes the result and adjudication digests, agreement and resolution coverage. Final adjudicated metrics require successful execution and resolved review for every scenario in the run.

```sh
.venv/bin/python -m evaluation score \
  --run-directory /tmp/reviewpilot-pilot-v1 \
  --adjudication /path/to/reviewer-decisions.json \
  --output /tmp/reviewpilot-pilot-v1-adjudicated.json
```

## Real-model procedure after explicit approval

Use the intended OpenAI model and a dedicated evaluation project with an approved spend limit. Supply the configured model through `OPENAI_REVIEW_MODEL` and any explicit protection settings through `AI_REVIEW_QUOTA_LIMIT`, `AI_REVIEW_QUOTA_WINDOW_SECONDS` and `AI_REVIEW_MAX_CONCURRENT`. Defaults are 100 attempts per 86,400-second window, two active leases and a 60-second provider timeout. The runner is sequential. It uses the application's quota functions against a dedicated SQLite ledger under `evaluation/.local/`. A filesystem lock serializes local real runs, and a durable marker prevents reuse of an approved run ID. The ledger is local to this checkout.

First generate the plan. Replace the two example rates with approved USD per million tokens. Omit `--prices` if pricing is unavailable. The planning estimate uses an input byte allowance and the production output-token cap. Completed responses can provide measured token counts and estimated cost at the supplied rates.

```sh
export OPENAI_REVIEW_MODEL='<approved model ID>'
.venv/bin/python -m evaluation plan \
  --model "$OPENAI_REVIEW_MODEL" --run-id pilot-v1-live-01 --expected-count 25 \
  --prices '<approved input rate>' '<approved output rate>'
```

Review the emitted model, count, quota settings, cost estimate, dataset and code versions with the approver. After explicit approval, inject `REVIEWPILOT_EVALUATION_OPENAI_API_KEY` into the environment from the dedicated project's secret store. Execute with the same plan arguments and the exact confirmation digest printed by the plan.

```sh
.venv/bin/python -m evaluation real \
  --model "$OPENAI_REVIEW_MODEL" --run-id pilot-v1-live-01 --expected-count 25 \
  --prices '<approved input rate>' '<approved output rate>' \
  --confirm '<approved plan digest>' --output /tmp/reviewpilot-pilot-v1-live-01
```

The CLI checks the plan before reading the dedicated key. It admits each invocation after screening and before the HTTP send. Previous runs can consume quota in the active window and result in quota denials. Preserve the ledger, partial output and consumed run ID after an interruption. A repeat requires a fresh run ID and approval. For variability measurements, record the seed and each repeat's model and settings, then report the observed range and denominators across runs.

## Repository-aware comparison

Use `--review-configuration repository-aware` with `offline`, `plan` or
`real` to run the same frozen scenarios with bounded supplemental evidence.
The default is `diff-only`. The repository-aware evaluator reads the synthetic
snapshot files locally and records selected context provenance alongside each
scenario. It uses the worker's default retrieval limits and records them in
run metadata. The plan confirmation binds the configuration and its token
allowance. Keep the same seed, model and matching protocol for comparison.
Scripted offline outputs verify retrieval and plumbing only.
