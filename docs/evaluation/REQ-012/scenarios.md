# REQ-012 verification scenario results

Statuses refer to the stated evidence. Scripted and fixture results establish evaluator and product behavior within the local test boundary. The [final acceptance report](../../requirements/REQ-012-final-acceptance-report.md) records runner totals, service environment and release gates.

| Scenario | Verification | Status | Evidence and limits |
| --- | --- | --- | --- |
| T001 | Pilot manifest integrity | Passed | `evaluation validate` and `test_evaluation.py` validated every manifest record. |
| T002 | Exact composition | Passed | 18 seeded, 3 test gaps, 4 clean. |
| T003 | Dataset and snapshots | Passed | Base, head, overlay and label digests checked. Original fixtures and baseline preserved. |
| T004 | Ground-truth isolation | Passed | Existing isolation tests and screened outbound checks across A–D. |
| T005 | Holdout independence | Blocked | No approved independent dataset. |
| T006 | Run metadata | Passed | Run IDs, realized prompt, model settings, tool pins and hashes retained. |
| T007–T010 | Precision, recall, F1, FDR | Passed | Formula regressions in `test_evaluation.py`. |
| T011 | FPR with defined negatives | Passed | `test_acceptance_evaluation.py` tests a defined negative unit and the published scorecard marks finding-level FPR null. |
| T012–T014 | Undefined ratios, duplicates, high-severity recall | Passed | Formula and deduplication checks, raw vs published counts and high-severity subset. |
| T015–T017 | Micro/macro, segments, repeats | Passed | `test_acceptance_evaluation.py`, `test_evaluation.py` and comparison scorecard. Live variability remains unmeasured. |
| T018–T019 | Diff-only isolation and context activation | Passed | Current schema on frozen equivalent inputs with retrieval flag and per-case provenance. |
| T020–T021 | Validation and combined activation | Partially Passed | Stage reached in both modes. Executor unavailable. |
| T022–T023 | Frozen equivalence and model/prompt provenance | Passed | Matching diff digests, same scripted model and recorded effective prompts. |
| T024 | Separate holdout evaluation | Blocked | Independent authorized dataset missing. |
| T025 | Missing results | Passed | No numeric live quality, validation yield or billed cost reported. |
| T026 | Webhook acknowledgment | Failed | PT-001 captured real local client timings and missed the proposed benchmark. |
| T027–T030 | Queue wait, processing, segmentation and percentiles | Passed | 60 paired service cases, 20 per band, and boundary/percentile regressions. Release targets evaluated separately. |
| T031–T034 | Token accounting, synthetic cost, estimate vs billed, ambiguous usage | Passed | Mock provider numeric callback, synthetic rates and timeout-with-unknown-usage logs exercised. |
| T035 | Retry and recovery | Partially Passed | `test_review_recovery.py` and disposable worker recovery. PT-001's later outage phase depended on its latency assertion. |
| T036 | Duplicate suppression | Passed | 400/500 duplicate webhook outcomes and 300/600 duplicate worker messages suppressed as additional paid calls. |
| T037–T038 | Dead-letter recovery and missed-event reconciliation | Passed | `test_review_recovery.py` and PostgreSQL semantic admission/reconciliation race. |
| T039–T040 | Partial outcome and manual retry | Passed | Review recovery/manual retry API regressions and synthetic browser states. |
| T041 | Worker restart recovery | Passed | Actual disposable prefork restart and Beat recovery. |
| T042 | Ambiguous paid-call replay | Passed | SEC-004 and REQ-007 regressions plus disposable restart avoiding replay. |
| T043–T044 | Authorization and revocation | Passed | SEC-002, signed integration and disposable revocation checks. Hosted behavior remains unverified. |
| T045 | Secret screening | Passed | SEC-003 synthetic canaries and current evaluator boundaries. |
| T046 | Prompt injection resistance | Partially Passed | Structural isolation and safe parsing exercised. Real model behavior unmeasured. |
| T047 | Validation isolation | Blocked | Real executor unavailable. Contract and fail-closed checks passed. |
| T048–T050 | Historical authorization, export redaction, audit and retention | Passed | Review history, SEC-003 and governance regressions, including disposable schema tests. |
| T051 | Telemetry redaction | Passed | Provider success and timeout diagnostics exclude synthetic canaries. Hosted APM settings unverified. |
| T052–T054 | Setup, eligible and ineligible events | Partially Passed | Local mocked setup, signed delivery through persistence, monitoring policy regressions. Protected hosted journey blocked. |
| T055 | Finding contract | Passed | Strict schema, evidence, impact and changed-file location tests, 300/300 scripted cases. |
| T056 | Validation evidence UI | Partially Passed | Component checks include matching and explicit opposing evidence. Real executor unavailable. |
| T057 | Versions and dispositions | Partially Passed | Component/API and PostgreSQL race checks. Full browser workflow pending. |
| T058–T059 | Retry and partial/failure UI | Passed | Synthetic browser fixture and component regressions. |
| T060 | Preferences and mock delivery | Passed | Preferences, recipient authorization, outbox, actual local Redis dispatch and mock provider acceptance. |
| T061 | Protected report links | Partially Passed | API denies lost scope and frontend component clears protected state. Hosted browser session/link exercise pending. |
| T062 | Keyboard accessibility | Partially Passed | Tab, Enter, visible outline, alert/status and 375 px fixture. Dashboard-wide coverage pending. |
| T063 | Negative and failure browser paths | Partially Passed | Synthetic retry request failure exercised. Hosted session expiry, deletion, conflict and related negative paths remain unverified. |
| T064 | Scorecard reproduction | Passed | Current comparison CLI, fixed fixture digests and repeat checks. Runtime and ID values are run-specific. |
| T065 | Traceability coverage | Passed | Final matrix covers all 71 rows from the source traceability matrix. |
| T066–T068 | Gates, evidence-backed status and mock-only email | Passed | Final report records historical proposals, current failures and every blocking dependency. |
