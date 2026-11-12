# REQ-006 — Run isolated validation and report tool evidence

## 1. Executive summary

ReviewPilot now has a disabled-by-default validation stage, a pinned Python tool
policy, snapshot staging, bounded evidence adapters, conservative finding
correlation, and authorized evidence reporting. The complete application path is
exercised using a recording executor that returns synthetic results. No reviewed
source or repository command was executed. Real isolated execution remains
blocked, and REQ-006 is not production ready.

## 2. Original requirements and gaps

The [project requirements](../project_requirements.pdf) §4.5–4.6 require
deterministic tools in isolation and review reporting with independent evidence.
The [REQ-001 backlog](REQ-001-implementation-backlog.md#req-006--run-isolated-validation-and-report-tool-evidence)
maps FR-05, FR-06.2, NFR-002, NFR-008, AC-005 and AC-006 to this work. Its gap
still existed: the legacy `ValidationResult` scaffold had a same-review FK,
but no producer, isolation boundary, telemetry, or assessment mapping. REQ-002
is an evaluation baseline; its labels and fixtures are not production evidence.

## 3. Existing architecture

Webhook and manual retry admission share the Celery task. The task atomically
claims a queued row. SEC-002 authorizes access through the live GitHub grant;
REQ-004 retrieves exact Git objects; SEC-003 screens input/output; SEC-004
reserves and releases the paid model attempt. REQ-005 verifies structured
findings and their location before committing the report. The dashboard already
uses native disclosures and renders AI text as text.

## 4. New validation architecture

After the model invocation is released and the output and line locations are
validated, the worker evaluates the independent validation policy. With an
admitted executor it would check access, stage Git blobs, recheck access before
each of two sequential jobs, normalize tool results, then recheck access before
persisting. The worker correlates against the findings being persisted, then
commits the report and its evidence with the existing Completed transition. An
unavailable executor, an unavailable snapshot or a tool failure does not
discard a safely authorized AI result. Revocation still stops protected
processing and disclosure. There is no new queue, review lifecycle state,
provider call, or recovery behavior.

## 5. Isolation boundary and threat model

The checked-in deployment describes a Render API and credentialed worker, with
no dedicated executor configuration or evidence of a verified sandbox, egress
policy or resource enforcement. This was an inspection of checked-in
configuration and prior [REQ-003 evidence](REQ-003-verification-report.md),
not inspection of hosted infrastructure. The local Docker socket denied access
to a read-only availability probe; no service was started.

The application has no executable fallback. The production admission function
returns no executor, independent of any environment setting. Tests inject a
recording in-memory executor to verify job shape, call order and reply
handling. They do not verify process, filesystem or network isolation;
credential mounts and ambient cloud identity; CPU/memory/process/disk
enforcement; timeout termination or cleanup. No external executor was used.

Repository content can be hostile even when consumed by a parser. The planned
boundary must be separate from the API, worker, DB and broker credentials.
The job contains policy, stable identities, and staged source, with no
application credentials or general-purpose command. The future boundary must
also prevent source and output from reaching its own logs, network or other jobs.

## 6. Supported languages and tools

| Tool adapter | Pin | Accepted rule | Evidence tested |
|---|---|---|---|
| Ruff | 0.11.13 | [F821: undefined name](https://docs.astral.sh/ruff/rules/undefined-name/) | Synthetic JSON and exit status |
| Bandit | 1.7.9 | [B506: unsafe YAML loading](https://bandit.readthedocs.io/en/1.7.9/plugins/b506_yaml_load.html) | Synthetic [JSON format](https://bandit.readthedocs.io/en/1.7.9/formatters/json.html), including errors and severity |

Scope is regular non-executable changed Python files. Other languages and test
execution are unsupported. These pins describe adapter contracts; the tool
binaries and their images were not executed or certified.

## 7. Tool admission and execution policy

`REVIEW_VALIDATION_ENABLED=false` is the default. Only an explicit `true`
requests validation. It does not admit an executor. There is no configurable
endpoint, image, tool identifier, argument override, repository configuration
or user-provided command path. The registry specifies fixed JSON output and
rules, isolated/no-cache Ruff settings, explicit image-owned Bandit INI,
and suppression bypass for both tools. Only bounded staged paths under a
fixed workspace prefix may become targets; an executor must pass them as
individual arguments without a shell. No dependency install, plugins from the
repository, build hooks, network or test scripts are admitted.

The policy requests one job per review at a time (two tools maximum), 8 seconds
per job, 1 vCPU, 256 MiB RAM, 16 processes, 16 MiB disk and 32 KiB output.
Production cross-review concurrency, streaming limits, CPU, memory, process,
disk and time enforcement belong to the missing execution boundary. Only
application-side staging, output parsing bounds and sequential dispatch were
tested. No image has been admitted.

## 8. Immutable snapshot handling

Authorization provides a live repository identity and full name; source is
read with the existing GitHub integration from the review head SHA and its
tree/blob IDs. The GitHub client verifies response IDs, blob length and Git
blob hash. The snapshot records both pinned SHAs. No mutable branch is used.
The stage considers at most eight changed Python files, 64 KiB each, 256 KiB
total, 10,000 tree entries, and a shared ten-second GitHub deadline. It rejects
unsafe paths, duplicate/colliding paths, non-regular objects, oversized blobs,
truncated trees and mismatched or missing entries. It does not fetch or extract
archives, clone repositories, follow symlinks, or write source to disk. The
authorized GitHub credential is not part of the executor request.

## 9. Tool evidence schema

Each normalized diagnostic records a stable evidence ID, approved rule,
repository path, line, fixed safe message and tool severity where available.
The parent run records the stable run ID, tool/version, config/profile,
UTC timestamps, outcome, exit code, parsing time, truncation and the bounded
diagnostic list; its length is the retained diagnostic count. Review, repository
ID, policy and both SHAs are recorded once at the report root. Jobs and replies
must agree on run ID, tool, version and full snapshot identity. Only successful
parses from completed runs can contribute evidence. Raw diagnostic messages,
source excerpts, raw output, URLs and arbitrary metadata are discarded.
Retained paths/records pass SEC-003 screening; a changed or unscreenable record
does not become evidence. Duplicate diagnostics do not increase evidence counts.

## 10. Evidence correlation rules

Policy v1 requires an allowlisted rule and category, an exact supported defect
title (case and whitespace normalized), the same path and the same single line.
A run and its evidence must belong to the same reviewed snapshot. Matching
attests to the narrow reported rule at that location, not to exploitability,
data flow, every claim in the AI explanation or the proposed fix. Unmatched
diagnostics remain in the review-level report. Evidence references are stable
and the read path verifies run and diagnostic identities and recomputes each
assessment from the findings belonging to the requested review.

## 11. Validation status semantics

- **Validated:** An eligible completed run produced directly matching evidence.
- **Unvalidated:** Disabled, infrastructure or snapshot unavailable, tool failed,
  timed out, unavailable, incomplete output, or no matching evidence. The reason
  is separate. An empty result never contradicts an AI finding.
- **Contradicted:** Reserved for independently established, explicit opposing
  evidence. Neither admitted rule can establish that a defect assertion is false.
  The dashboard representation is exercised with a synthetic payload; the
  backend intentionally emits no contradiction in policy v1.
- **Not applicable:** A successfully selected validation scope or finding has
  no relevant supported coverage. Infrastructure failure has a separate status.
- **Not recorded:** Historical rows or rejected persisted evidence carry no
  assessment claim.

## 12. Confidence handling

The original AI confidence remains the existing numeric value. The report and
dashboard show independent assessment separately. There is no recalibration.

## 13. Database and migration changes

Revision `0011` adds one nullable `reviews.validation_report` JSONB column.
The report is owned by one review and committed atomically with its findings.
Snapshot ownership is checked at write time; scope, deterministic IDs and
same-review evidence links are revalidated on read. Nested evidence references
are enforced in application code, not by database FKs. The legacy
`validation_results` table and its same-review FK are untouched: its statuses
and arbitrary text output describe a different contract. Existing reports,
provenance and retry relationships are unchanged; no backfill occurs. Downgrade
removes the validation column and its reports. No production migration ran.

## 14. API changes

`GET /api/reviews` adds nullable review `validation` and finding `validation`.
The review object includes policy/snapshot, enabled/attempted flags,
execution status, incomplete coverage, run data and diagnostics. Finding
objects reference evidence IDs and list the assessment, reason and applicable
tools. The existing live grant, scoped query, no-store response and read
screening still apply. A malformed or wrongly scoped report is withheld
without suppressing the verified AI review.

## 15. Dashboard changes

The existing review details show execution status, status counts, tools
attempted, unavailable/failed/timed-out tools, provenance and all retained
diagnostics. Findings show a text label with a decorative icon, reason, tool
coverage and related evidence, separate from AI confidence. Native disclosures
and escaped text remain. Component tests inspect semantics and escaping;
an authenticated live browser and screen reader were not used.

## 16. Security regression results

The offline suite exercised SEC-002 scoping and revocation, SEC-003 screening
and safe display, SEC-004 paid-attempt deduplication and quota behavior, and the
REQ-004/004A/005 contracts. REQ-006 adds tests for no fallback, revocation before
dispatch, source/credential separation in the request shape, path and snapshot
bounds, mismatched executor identity, safe serialization, timeout reporting,
and withholding out-of-scope evidence. No credentials or live provider calls
were used.

## 17. Performance and cost considerations

The app records snapshot preparation, job round-trip, output parsing and
correlation timing; stage logs report elapsed time and counts by outcome.
There is no executor queue or actual sandbox startup/resource data. No extra
AI calls are made and no new resource cost or latency was measured. The
future executor will incur compute, storage, transfer and operational costs;
budget and enforce global limits before admitting it.

## 18. Automated test results

| Suite | Passed | Failed | Skipped | Blocked (subset of skipped) | Additional collected tests not run |
|---|---:|---:|---:|---:|---:|
| Backend | 621 | 0 | 14 | 14 | 0 |
| Frontend | 41 | 0 | 0 | 0 | 0 |
| Total | 662 | 0 | 14 | 14 | 0 |

The TypeScript/Vite production build passed. Migration evidence consists of a
SQLite upgrade/downgrade rehearsal preserving a historical row and generated
PostgreSQL upgrade/downgrade SQL.

Suite-level skips are 7 opt-in PostgreSQL/Redis workload/service tests and 7
PostgreSQL race tests. They are blocked coverage and are counted once. Isolation
verification (T012–T014 and T018), actual termination/cleanup behavior (the
infrastructure part of T015), actual approved-binary execution, and a live
staging/browser journey were not run. Test runner normalization (T021) is out of
scope while test execution is disabled; backend contradiction production
(T028) is unsupported by the two admitted rules. T011 verifies request shape
only; T047 verifies component semantics rather than assistive technology.
The synthetic tests cover the remaining application behaviors as groups, not
as one test case per requirement ID.

## 19. Known limitations and residual risks

Matching is intentionally narrow and may leave relevant AI findings
unvalidated. The adapters do not prove semantic correctness. Tool version,
configuration and content transfer need certification at the execution
boundary. No project-wide, test, or multi-language support. Stored evidence is
bounded and sanitized, but secret screening cannot recognize every unknown
credential format; use synthetic inputs during executor verification.
The current serial stage must be rechecked against the Celery time budget and
GitHub grant latency before enabling any real executor.

## 20. Acceptance criteria

| Area | Outcome |
|---|---|
| Allowlist, unsupported tools, immutable snapshot, command exclusion | Implemented; application contract tested with synthetic inputs |
| Credential exclusion, filesystems, network, resources, cleanup | Request shape tested; real boundary blocked |
| Linter and security adapters | Implemented and tested against synthetic structured output; no binaries run |
| Test runner | Disabled pending verified isolation |
| Evidence, provenance, correlation, confidence and status | Implemented for positive findings and truthful lack of coverage; explicit backend contradiction unavailable |
| Persistence, API and dashboard, historical compatibility | Implemented and tested with SQLite, authorized API and rendered components; PostgreSQL SQL generated offline |
| Existing webhook/retry/AI/security contracts | Offline regressions passed; real-service/race verification skipped |
| REQ-007 scope | Not implemented |

## 21. Modified files

- Validation package: `backend/app/validation/` (contracts, policy, snapshot,
  executor, adapters and orchestration).
- Settings and persistence: `backend/.env.example`, `backend/app/config.py`,
  `backend/app/models/review.py`, `backend/alembic/versions/0011_validation_report.py`.
- Pipeline and API: `backend/app/reviews/{results,routes,service,tasks}.py`.
- UI: `frontend/src/ReviewInbox.tsx`.
- Verification: `backend/tests/{conftest,test_validation,test_review_inbox,test_models}.py`
  and `frontend/tests/review-inbox.test.mjs`.

## 22. Deployment prerequisites

Select an independently administered sandbox and admit only verified,
digest-pinned images for the two tool contracts. Enforce a non-root identity,
a read-only image, a fresh workspace, no host sockets/mounts/metadata/credentials,
denied egress, bounded streamed artifacts, per-job and fleet quotas, hard
termination and cleanup. Verify with adversarial synthetic jobs on disposable
infrastructure, including credential and network probes, denied reads,
resource exhaustion, malformed output, timeout and cleanup. Verify trusted
transport identity and job binding, plus real tool/version/config behavior.
Run the migration against disposable PostgreSQL and rehearse rollout with
matched API/worker/frontend versions before authorizing any rollout. Keep
execution disabled until that evidence is available.

## 23. Recommended next task

Close the REQ-006 executor verification gate. The next backlog requirement is
REQ-007 — Stage Retry, Partial Outcomes, and Reconciliation. It was not started.
