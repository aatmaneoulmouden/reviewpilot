# REQ-012 final acceptance report

November 14, 2026 · ReviewPilot · Base revision `53a43802b6ff2a644483ccf303d5239774a3f872`

## 1. Executive summary

**Release recommendation — Not Ready for Release.** The frozen pilot, local product regressions, disposable PostgreSQL/Redis/Celery workflows and a synthetic review browser fixture were exercised. Two webhook burst runs exceeded the existing proposed p95 benchmark. The current tree has no approved independent validation executor. Live model quality, protected hosted workflows and production data-handling gates remain unverified.

## 2. Project scope

ReviewPilot accepts signed GitHub PR events for monitored repositories, analyzes pinned diffs with optional repository context, and presents structured advisory findings with optional independent evidence. Its workflow includes current authorization, review versions, dispositions, export, retry, reconciliation, governance and asynchronous notifications.

## 3. Requirements coverage

The final matrix covers all 71 original and decomposed FR, NFR and AC rows. It retains original requirement numbering and identifies the environment and residual risk for each result. The scenario register covers T001 through T068 and distinguishes tool-executor, browser, quality and infrastructure evidence. [Traceability](REQ-012-traceability-matrix.md) · [Verification scenarios](../evaluation/REQ-012/scenarios.md)

## 4. REQ-002 pilot verification

The manifest loader verified 25 unique IDs, 18 seeded defects, three test gaps and four clean controls. The dataset consists of one common base and 25 immutable overlays. Their canonical SHA-256 digests and the reconstructed heads match the manifest. Git-shaped base and head IDs derive from the digests. The language distribution is 18 Python, six TypeScript and one SQL. Clean controls have no seeded issue in the manifest. Labels, expected locations and matching evidence stay evaluator-side. Outbound isolation is checked again after retrieval and screening. Fixture contents and baseline history were preserved.

| Baseline milestone | Status |
| --- | --- |
| Versioned fixtures and scoring harness | Verified locally |
| Archived offline scripted baseline | Verified as scripted |
| Current-contract offline repeats | 300 of 300 completed |
| Real model baseline | Blocked by model and spend approval |
| Independent ground-truth/finding adjudication | Not performed |
| Separate holdout | Missing |

[Original PDF](../project_requirements.pdf) · [Preserved baseline](../evaluation/REQ-002-baseline-report.md) · [Protocol](../evaluation/REQ-012/protocol.md)

## 5. Comparative experiment

A is diff-only, B adds repository retrieval, C requests independent validation on diff-only output, and D requests both. There were three runs per mode, seeded 2–4, with 25 equivalent base inputs per run, the current finding schema and the same scripted provider. The context mode uses the production retrieval rules and context prompt extension, with a recorded fallback prompt when no context is selected. Validation is downstream of the model. In C/D all 150 reviews reached the stage and returned `executor_unavailable`. The tool versions are configuration pins. No tools ran in the comparison. The experiment records raw candidates before exact deduplication and published candidates after it. No human review policy was applied. [Scorecard and run metadata](../evaluation/REQ-012/scorecard.json)

## 6. Quality metrics

The following are **scripted evaluator checks**. Each column summarizes three runs of the same 25 cases. Scripted rates were identical across repeats.

| Metric per repeat | A | B | C | D |
| --- | ---: | ---: | ---: | ---: |
| Finding TP / FP / FN | 20 / 1 / 1 | 20 / 1 / 1 | 20 / 1 / 1 | 20 / 1 / 1 |
| Precision / recall / F1 | 95.2% / 95.2% / 95.2% | 95.2% / 95.2% / 95.2% | 95.2% / 95.2% / 95.2% | 95.2% / 95.2% / 95.2% |
| High/Critical recall | 13/14 | 13/14 | 13/14 | 13/14 |
| Test-gap recall | 3/3 | 3/3 | 3/3 | 3/3 |
| FDR | 1/21 | 1/21 | 1/21 | 1/21 |
| Clean PR TN / false alarms | 3 / 1 | 3 / 1 | 3 / 1 | 3 / 1 |
| False findings per PR / per clean PR | 0.04 / 0.25 | 0.04 / 0.25 | 0.04 / 0.25 | 0.04 / 0.25 |
| Raw findings / published findings | 22 / 21 | 22 / 21 | 22 / 21 | 22 / 21 |
| Schema and changed-file locations | 25/25 | 25/25 | 25/25 | 25/25 |
| Validation yield | N/A | N/A | Unavailable | Unavailable |
| Median of run medians, evaluator ms | 4.07 | 6.84 | 4.20 | 7.34 |
| Live quality and cost per review | N/A | N/A | N/A | N/A |

The scripted omission was PR-02/1. PR-22 produced the clean false alarm and PR-01 had the deduplicated finding. Macro category precision/recall/F1 over defined groups were 66.7%/97.2%/65.7%. The machine-readable results include clean, test-gap, seeded, language, size and high-severity summaries and the representative matched outcomes with empty adjudication fields. Finding-level TN, FPR and accuracy are unavailable because the negative controls are PR-level. The archived mixed-unit FPR and accuracy do not support acceptance.

## 7. Incremental quality results

B activated bounded repository retrieval on frozen synthetic inputs. Its median local context-stage duration across repeat medians was 1.03 ms. D measured 1.00 ms for that stage. C/D took about 0.22 ms to return validation unavailable. The scripted answers cannot estimate detection or false-positive improvements. Evidence yield, contradiction discovery, validation overhead, reviewer time, disposition rates and cost differences remain unmeasured. Prefer paired case deltas and separate published and evidence-supported views when actual samples exist.

## 8. Review quality limitations

Three scripted repeats give zero change in quality scores by construction. The 25 cases include four clean controls, so one alarm moves the clean rate by 25 percentage points. All pilot inputs are in the small REQ-003 size band. Output fields and lines were checked, with semantic accuracy and injection resistance requiring independent real-model and human evidence. Three paired live repeats and paired case-level confidence intervals are proposed. Holdout cases, approved sampling and independent reviewers remain pending.

## 9. Performance

The current base revision ran on a fresh disposable PostgreSQL 16/Redis 7 stack with real local FastAPI, Celery prefork and synthetic GitHub/OpenAI. The service suite used an archived copy with isolated loopback ports and Compose name. It predates the added REQ-012 log fields. The working-tree regression tests exercised those fields separately. All 60 paired webhook-to-terminal cases completed. The admission clock uses persisted creation time and the client measurement begins before HTTP send.

| Size | n | Webhook p50 / p95 s | Admission-to-claim p50 / p95 s | Claim-to-terminal p50 / p95 s | Admission-to-terminal p50 / p95 s |
| --- | ---: | ---: | ---: | ---: | ---: |
| Small | 20 | 0.89 / 2.90 | 17.43 / 31.20 | 2.33 / 6.47 | 19.69 / 33.51 |
| Medium | 20 | 0.89 / 2.94 | 17.92 / 32.24 | 2.31 / 6.38 | 20.21 / 34.53 |
| Large | 20 | 0.91 / 2.94 | 18.41 / 32.19 | 2.34 / 2.92 | 21.30 / 34.51 |

Startup p95 from client send to claim was 31.20, 32.28 and 32.23 s. Both 500-request bursts recorded 100 unique admissions and 400 duplicates. First-run p95/p99 were 1.99/3.22 s. The idle rerun measured 1.23/1.37 s. The proposed p95 ceiling of 1 s failed twice. The proposed p99 ceiling of 3 s failed once. The scaled service workload used fixed simulated provider delay. The small scripted evaluator's provider-boundary medians by mode were 1.99/2.76/1.99/2.88 ms. Live provider timing, tool queue/run latency, separately measured network diff retrieval duration and hosted client-send-to-terminal duration remain unavailable. Client-to-claim and admission-to-terminal timestamps cannot be combined by summing percentiles. See the service evidence for sample counts and additional percentiles. [Performance evidence](../evaluation/REQ-012/performance.json)

## 10. Cost

The paid sample and invoice sample both have n=0. No external model calls were made. Production logs now expose numeric input/output usage when reported and explicit unknown usage after admission when the response is unavailable. The evaluator's numeric usage path and estimated pricing calculation passed with synthetic tokens and rates. Prices, cached and other billable categories, model/project invoice reconciliation, dollars per review, retrieval token overhead and validation infrastructure costs are unverified. Do not impute zero for ambiguous requests. The worker load processed 600 task messages as 300 logical reviews with 300 provider calls. The webhook path avoided additional jobs for 400 duplicate responses per burst. Policy tests exercised branch and language exclusions before model work. These are work counts and cannot establish dollar savings.

## 11. Reliability

| Control | Observed outcome and environment |
| --- | --- |
| Worker restart and stale paid attempts | Disposable prefork/Beat recovery in 62.89 s after the test's injected age and restart. The original ambiguous attempt was not replayed. |
| Webhook and worker deduplication, concurrency, quotas | Disposable PostgreSQL races and worker batches passed durable uniqueness and one-provider-call regressions. |
| Bounded transient GitHub/review retry, retry exhaustion, stale completion, partial preservation, dead-letter recovery, reconciliation and backpressure | Local isolated and mocked pipeline regressions passed. PostgreSQL confirmed due-retry claim uniqueness, manual retry races and webhook/reconciliation admission uniqueness. |
| Redis and notification isolation | Disposable notification dispatch recovered from broker unavailability via actual Redis with an isolated queue and simulated provider. The PT-001 socket-outage phase for reviews was not reached because each burst failed the earlier latency assertion. |
| Migration and retention | Disposable schema regressions exercised historical backfill, audit privileges, concurrency, deletion rollback and retry. |

## 12. Security

SEC-002–004 regressions ran locally, with disposable PostgreSQL and prefork checks for quota contention, rollback and committed revocation. Current code rechecks access after reservation immediately before sending, and retains the connection lock through the HTTP call. The historical REQ-003 finding predates that implementation. Hosted revocation propagation and deployment roles still need evidence. Tests covered scoped history, export redaction, protected dispositions and settings, secret screening and safe diagnostics. The prompt and tool boundary tests establish separation of untrusted input, absence of model-controlled tools and bounded normalized evidence. Behavioral injection resistance and real sandbox resource, network and credential isolation are blocked. Validation fails closed in the current tree. [Security baseline](../security/SEC-005-security-regression-report.md)

## 13. User experience and accessibility

The synthetic browser fixture used the real ReviewInbox component and application CSS with external font loading removed. Tab reached Retry Review with a 3 px focus outline. Enter announced the injected request failure via an alert. A second activation announced the queued retry, disabled the original control and exposed View retry attempt. Activating that control invoked the fixture callback. Failed and partial statuses were textual, with advisory copy and unavailable validation visible. At a 375 px viewport the reported scroll width was 360 px. Component tests exercised monitoring, history, filtering, pinned evidence, versions, disposition controls, notification preferences and governance. Hosted Clerk sign-in, installation, closed-loop authorization, expiry/deletion/conflict paths, actual export, dialogs and dashboard-wide keyboard, assistive technology and responsive checks are unverified.

## 14. Email notification verification

| Layer | Result |
| --- | --- |
| Notification subsystem | Implemented. Completed, partial and terminal-failure intents, current grant/preferences, durable outbox and safe content exercised. |
| Mock-provider integration | Passed. Deduplication, backoff, provider failure isolation and synthetic acceptance exercised. PostgreSQL concurrency and Redis dispatch verified separately. |
| Real provider API acceptance | Not Verified |
| Actual mailbox delivery and sender-domain verification | Not Verified |
| Production delivery readiness | Not Verified |

No real email was sent. [REQ-011 implementation evidence](REQ-011-implementation-report.md)

## 15. Regression tests

| Runner | Passed | Failed | Skipped | Deselected |
| --- | ---: | ---: | ---: | ---: |
| Working-tree backend | 747 | 0 | 26 | 0 |
| Disposable service selection | 25 | 1 | 0 | 143 |
| Disposable rerun and PostgreSQL manual retry | 4 | 1 | 0 | 31 |
| Frontend Node components | 57 | 0 | 0 | 0 |

The two service failures are two executions of PT-001. Every working-tree skip was exercised in the disposable selections, which overlap four already-run boundary cases. The frontend build passed. The synthetic browser fixture was exercised manually and is outside runner totals. Live model, independent holdout, actual tool sandbox, hosted end-to-end and live email were not run. Blocked scenarios are itemized separately from runner skips in the [scenario register](../evaluation/REQ-012/scenarios.md). [Runner evidence](../evaluation/REQ-012/test-results.json)

## 16. Release gates

| Gate | Basis | Current disposition |
| --- | --- | --- |
| Quality and high-severity recall | **Proposed** by PDF §7.7. Precision ≥85%, recall ≥80%, fewer than 0.5 false findings per PR and no high-severity recall regression. | Blocked. Live has zero cases and no adjudicated baseline or holdout. |
| Schema and injection safety | Original strict contract. **Proposed** 100% schema/immutable-location compliance for published current-contract findings and zero confirmed boundary violations in the acceptance corpus. | Scripted contract checks passed. Real model and hosted safety unverified. |
| Authorization, isolation and paid replay | Original authorization, tool isolation and durability requirements. Critical breaches veto release. | Local authorization/no-replay tests passed. Actual isolated execution and hosted controls blocked. |
| Acknowledgment and queueing | **Proposed** REQ-003 p95 acknowledgment ≤1 s, p99 ≤3 s for burst, staging admission-to-claim p95 ≤30 s. | Local proposed benchmark failed. All three paired queue p95s exceeded 30 s in the disposable run. Hosted gate unverified. |
| Startup and completion | **Proposed** REQ-003 p95 startup ≤35 s and size-band completion ≤60/90/150 s. | Local paired results were within these proposed bounds. Staging unverified. |
| Recovery and data integrity | **Proposed** REQ-003 unexpected failure under 1% in 30 days and stale recovery within 20 minutes. No semantic duplicate paid execution. | Local dedup/recovery passed selected tests. Thirty-day failure and outage acceptance remain open. |
| Cost | **Proposed** 100% paid-attempt classification and finance-approved per-review and test-window USD ceilings, parameterized by model and size. | No approved USD ceiling or observed live cost. |
| Usability and accessibility | **Proposed** completion of every required hosted journey and keyboard-only operation of all primary controls. | Partial fixture/component evidence. Hosted acceptance blocked. |

## 17. Requirements traceability

The [final traceability matrix](REQ-012-traceability-matrix.md) extends REQ-001. Original AC outcomes are AC-001, AC-002 and AC-003 Partially Passed, AC-004 Passed in its tested contract scope, AC-005 through AC-008 Partially Passed, and AC-009 Blocked.

## 18. Known defects

| ID | Severity | Observation |
| --- | --- | --- |
| REQ012-01 | High release risk | PT-001 burst regression against the existing proposed p95 benchmark reproduced on an idle rerun. Cause is unverified. |
| REQ012-02 | High release risk | Approved validation executor absent. Validation-enabled reviews have no independent tool evidence. |
| REQ012-03 | Medium | Queued retry disables the focused control, and focus returned to the document before View retry attempt was manually focused. A predictable focus destination requires dashboard-wide verification. |
| REQ012-04 | Medium | Stage and outbox state can be joined by review UUID, but exact broker enqueue duration and consistent cross-path correlation coverage remain incomplete. |

## 19. Blocked verification

| Attempted | Blocker and safe next verification |
| --- | --- |
| Four-mode scripted runs and key-free live protocol | Dedicated model/spend approval, admitted executor and measured rates required. Use capped, digest-confirmed plans. |
| Ground-truth isolation and pilot scoring | No independent reviewers or approved holdout. Preserve pilot lineage and arrange two independent votes and a third adjudicator. |
| Browser fixture and component tests | No designated Clerk/GitHub sandbox credentials or hosted frontend/backend pairing. Run protected flows with least-privilege disposable identities and synthetic PRs. |
| Validation adapter and mock evidence tests | Adopt and verify an independent credential-free executor before testing live tool boundaries. |
| Governance and simulated notification delivery | Deployed governance configuration, real sender domain, approved recipient and provider credentials absent from this verification. Verify with explicit authorization. |
| Review Redis outage branch | Burst latency assertion aborted the containing test twice. Re-run an independent focused outage benchmark on disposable services. |

## 20. Residual risks

Unknown live precision and high-severity recall, small clean-control sample, unverified validation isolation, hosted grant propagation and data governance, and burst latency regressions dominate the decision. Benchmarks ran on a local host, with synthetic external dependencies and one installation. Approval of release thresholds, cost ceilings and residency/retention policy remains open.

## 21. Release recommendation

**Not Ready for Release.** The repeated acknowledgment miss, missing independent validation and absent real quality and hosted authorization evidence prevent release sign-off. Existing local tests support continued synthetic acceptance work.

## 22. Required remediation

- Backend and infrastructure owners reproduce acknowledgment and queue latency on a representative, isolated staging workload. Run the Redis outage branch independently so latency assertions cannot mask recovery evidence.
- Security and infrastructure owners admit and verify the independent validation boundary, current hosted authorization, role privileges, data handling and logging controls.
- Evaluation owner obtains model/spend and holdout approval, runs paired repeats and the untouched holdout, and collects independent reviewer decisions.
- Product and operations owners approve quality, reliability, cost and accessibility gates before evaluating release again. Exercise protected browser flows and authorize a dedicated sender and recipient for live email acceptance.

## 23. Modified files

- Evaluator and CLI under `backend/evaluation/`, including four-mode execution, run provenance, telemetry, scoring and comparison summaries.
- Privacy-safe webhook and provider measurements in `backend/app/webhooks/routes.py` and `backend/app/reviews/service.py`.
- Regression updates in `backend/tests/test_evaluation.py`, `test_review_processing.py` and `test_acceptance_evaluation.py`.
- REQ-012 protocol, scenario register, JSON evidence, final traceability and this report, with a link from the original matrix.

## 24. Final status

**REQ-012 evaluation deliverable — Partially Completed.** The local evaluation, evidence and release assessment are complete. Acceptance of AC-009 remains **Blocked**. Independent validation, adjudicated live quality, a separate holdout, hosted protected acceptance and real email delivery remain open.
