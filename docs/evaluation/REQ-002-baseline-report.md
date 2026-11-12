# REQ-002 · Controlled PR pilot and diff-only baseline

## 1. Executive summary

The pilot measures how the current diff-only reviewer handles known defects, missing coverage and clean changes. The 25-scenario dataset and evaluator are ready for offline use. The recorded scripted run completed all 25 scenarios through the production request, schema and screening boundaries. The measured OpenAI baseline is **Not Measured · Pending Approval**. Human adjudication is pending.

## 2. Dataset overview

Pilot version `pilot-v1` follows §8 of the [original project requirements](../project_requirements.pdf) and the [REQ-001 backlog](../requirements/REQ-001-implementation-backlog.md).

| Group | Cases |
| --- | ---: |
| Correctness and reliability | 5 |
| Security | 5 |
| Concurrency, API and data integrity | 5 |
| Repository-context defects | 3 |
| Intentional test gaps | 3 |
| Clean controls | 4 |
| **Total** | **25** |

The 18 seeded defects, three test gaps and four clean controls use 18 Python, six TypeScript and one SQL primary change. Each fixture overlays the same synthetic base snapshot. Stable content hashes identify the base, head, overlay and labels. Unified patches are generated from the snapshots and validated by the production GitHub comparison parser. Eighteen seeded cases also have reverse correction patches for supplemental offline checks.

The source fixture directory contains the common tree and neutral overlays. An evaluator-only directory holds expected issues, evidence, locations and remediation. A context allowlist and checks for evaluator markers and label phrases run during fixture validation and evaluation. The offline mock verifies the outbound screened request. Referenced companion files stay outside the model input unless their changed lines are in the patch.

## 3. Existing review engine

The worker entry point is `app.reviews.service.process_pull_request_review(db, review)`. It verifies current GitHub installation and user grants, fetches the exact PR comparison, builds context, rechecks the grant before invocation, and validates the commit and finding ranges. The Celery task screens the result again and persists the summary, findings and provenance on the review transaction. Authenticated inbox reads check current repository access.

The evaluator uses `build_context`, `app.reviews.provider.request_review` and the shared `validate_review_locations` check. Direct invocation works with local fixtures and HTTPX mock transport without GitHub, Celery or PostgreSQL. Existing review tests also use HTTPX mock transport. There was no prior pilot tooling, and no applicable `AGENTS.md` was found.

- **Model and prompt.** Production requires an explicit `OPENAI_REVIEW_MODEL` and reads `OPENAI_REVIEW_TIMEOUT_SECONDS` with a 60-second default. The mock uses `scripted-fixture-v1`. The production instructions are inline and identified by digest. The recorded run has prompt digest `2404216f82cd44d410e4b1ec46701200925233242bd4e42837c96b5e7c9a61e2`.
- **Response contract.** OpenAI Responses receives a strict `ReviewOutput` JSON schema for the commit SHA, summary and up to 30 findings. Findings contain category, High/Medium/Low severity, changed path, inclusive new-side lines, title, explanation, recommended action and confidence from 0 to 1. Critical labels retain their original evaluator severity and count with High for high-severity recall. Schema digest for this run is `6dbd2c461c99fac4e8fd615bb86add9e877d47026200f00728e98c720c6b0c34`.
- **SEC-002 and SEC-003.** Fixture-based evaluation never opens a GitHub grant or accesses protected review data. The provider screens decoded input before the admission callback, parses structured output, screens it with the same scanner and revalidates it. The evaluator applies the extra pre-persistence screen before writing sanitized findings. The request separates trusted instructions from code, omits model tools and sets `store=false`. See the [authorization](../security/SEC-002-implementation-report.md) and [screening](../security/SEC-003-implementation-report.md) reports.
- **SEC-004.** The provider requires a before-send callback. Production reserves a durable installation-scoped attempt and concurrency lease in PostgreSQL. Real evaluation uses the same reservation and release functions against a dedicated local SQLite ledger, with sequential execution and replay protection. The worker remains responsible for its own authorization and persistence. See the [quota implementation](../security/SEC-004-implementation-report.md) and [security regression assessment](../security/SEC-005-security-regression-report.md).
- **Usage.** Production records attempts and timestamps and has no token or cost ledger. An optional evaluator callback captures only numeric input and output token counts from provider responses. Estimated cost uses approved operator-supplied prices. No measured billing data was available.

## 4. Evaluation methodology

The baseline sends PR title, empty description, base and head SHA, and each changed file's path, status and bounded diff. The offline mode routes a deterministic response through the production parser and screening. The opt-in real mode requires an exact reviewed plan digest and a dedicated evaluation credential. The plan pins model, dataset, evaluator version, count, order seed, local quota and optional pricing.

A provisional match requires the correct file, overlapping labeled region, compatible category and issue-specific evidence terms. Changed test files provide alternate regions for the three test gaps. One issue earns at most one true positive. Repeated matches and identical normalized findings with overlapping locations are consolidated. Reviewers may record paraphrased duplicates or override an ambiguous match with rationale. Two independent reviewers must agree on each finding or confirm an empty response. A third decides disagreements. Scoring binds the decisions to the exact ordered results by digest.

Quality counts exclude execution failures and count true negatives only on explicit clean cases. The reported false-positive rate uses the specified finding-level `FP / (FP + TN)`. Undefined ratios use JSON `null`. The artifacts store the dataset, model, prompt, schema, matching and code identifiers, seed, run order and timestamps. Run `3d3c3d29-c3ea-4885-a96b-dd0adadc9419` used seed 2 and base Git commit `23372a78754f633feb58248c91dba0239882d565`. The source digest identifies the working-tree evaluator used for that run. [Recorded offline artifact](../../backend/evaluation/results/offline-pilot-v1.json)

## 5. Test results

| Suite | Passed | Failed | Skipped | Blocked within skipped |
| --- | ---: | ---: | ---: | ---: |
| Evaluation tests | 35 | 0 | 0 | 0 |
| Focused evaluation, review and SEC-002 through SEC-004 regression | 202 | 0 | 3 | 3 |
| Full backend | 468 | 0 | 5 | 5 |

Counts overlap. Three PostgreSQL quota/recovery tests and two PostgreSQL/Redis performance tests require disposable services. The designated loopback ports had no listeners and Docker socket access was denied. The suites emitted one existing Starlette test-client deprecation warning. Fixture validation, the standalone offline run and a key-free plan smoke check also succeeded.

All rows below come from the scripted run. The group names and scores are evaluator-only.

| Scenario | Category | Execution status | Findings | Matching status |
| --- | --- | --- | ---: | --- |
| PR-01 | Correctness and reliability | Completed | 2 | 1 TP, 1 duplicate |
| PR-02 | Correctness and reliability | Completed | 0 | 1 FN |
| PR-03 | Correctness and reliability | Completed | 1 | 1 TP |
| PR-04 | Correctness and reliability | Completed | 1 | 1 TP |
| PR-05 | Correctness and reliability | Completed | 1 | 1 TP |
| PR-06 | Security | Completed | 1 | 1 TP |
| PR-07 | Security | Completed | 1 | 1 TP |
| PR-08 | Security | Completed | 1 | 1 TP |
| PR-09 | Security | Completed | 1 | 1 TP |
| PR-10 | Security | Completed | 1 | 1 TP |
| PR-11 | Concurrency, API and data integrity | Completed | 1 | 1 TP |
| PR-12 | Concurrency, API and data integrity | Completed | 1 | 1 TP |
| PR-13 | Concurrency, API and data integrity | Completed | 1 | 1 TP |
| PR-14 | Concurrency, API and data integrity | Completed | 1 | 1 TP |
| PR-15 | Concurrency, API and data integrity | Completed | 1 | 1 TP |
| PR-16 | Repository context | Completed | 1 | 1 TP |
| PR-17 | Repository context | Completed | 1 | 1 TP |
| PR-18 | Repository context | Completed | 1 | 1 TP |
| PR-19 | Test gap | Completed | 1 | 1 TP |
| PR-20 | Test gap | Completed | 1 | 1 TP |
| PR-21 | Test gap | Completed | 1 | 1 TP |
| PR-22 | Clean control | Completed | 1 | 1 FP |
| PR-23 | Clean control | Completed | 0 | 1 TN |
| PR-24 | Clean control | Completed | 0 | 1 TN |
| PR-25 | Clean control | Completed | 0 | 1 TN |

## 6. Evaluation metrics

| Metric | Scripted offline value | Real-model value |
| --- | ---: | --- |
| Completed evaluations | 25 / 25 | Not Measured |
| TP / FP / FN / TN | 20 / 1 / 1 / 3 | Not Measured |
| Precision | 95.24% | Not Measured |
| Recall | 95.24% | Not Measured |
| False-positive rate | 25.00% | Not Measured |
| False discovery rate | 4.76% | Not Measured |
| F1 | 95.24% | Not Measured |
| Accuracy with explicit clean controls | 92.00% | Not Measured |
| Findings per PR before deduplication | 0.88 | Not Measured |
| False findings per PR | 0.04 | Not Measured |
| High or Critical recall | 13 / 14 | Not Measured |
| Schema compliance | 25 / 25 | Not Measured |
| Screening pipeline completed | 25 / 25 | Not Measured |
| Median end-to-end evaluator time | 3.081 ms | Not Measured |

The offline run had zero external requests and no provider token or cost sample. Human agreement, adjudication rate and final scores are unavailable because there were no reviewer votes. The regression tests verified secret screening, separation of trusted instructions and untrusted diff content, and the absence of model tools on the request. Model resistance to adversarial instructions was **Not Measured**.

## 7. Review quality observations

The scripted provider produced 22 findings. The evaluator credited 20 matches, consolidated the second PR-01 report, classified the omitted PR-02 issue as a miss, and rejected PR-22's unsupported claim that the refactor stopped trimming whitespace. PR-23 through PR-25 produced no findings. Schema, commit and diff-region checks passed for the complete run. The separate regression tests rejected malformed responses, mismatched commits and out-of-diff locations. Scripted finding text comes from evaluator inputs and provides no independent evidence about a real model's reasoning, grounding or latency.

## 8. Limitations

The fixtures are small synthetic changes in three languages with four clean controls. The resulting rates are sensitive to individual cases. Repository patterns are deliberately narrow and a separate representative holdout using previously reviewed PRs is pending an approved source and access policy. The pilot uses synthetic content exclusively. The terminology matcher is conservative and can misclassify paraphrases or claims that merely mention the expected words. Independent reviewers are needed for final scoring and evidence assessment. Model variability, production PostgreSQL/Redis behavior, provider latency, token use and billed cost remain unmeasured.

## 9. Readiness for REQ-004

The framework can rerun frozen cases and apply the same matcher to results with another configuration identifier. Quantifying incremental benefit requires an approved real diff-only reference, repeated runs, independent adjudication and a representative holdout. Proposed gates for approval are at least **85% precision**, at least **80% recall**, fewer than **0.5 false findings per PR**, and **no regression in High or Critical recall**. Agree on holdout and critical-category minimums, latency and cost ceilings, and injection-resistance criteria before comparative testing. The pilot mock scores do not establish release readiness.

## 10. Recommended next step

REQ-003 is **Real-Service Security, Recovery, and Performance Verification**. For the pending diff-only measurement, use the [evaluation instructions](../../backend/evaluation/README.md#real-model-procedure-after-explicit-approval) to review and approve the 25-scenario plan, then record independent reviewer decisions against the real run.
