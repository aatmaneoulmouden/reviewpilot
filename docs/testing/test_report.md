# ReviewPilot — MIS-7623 Stage 2 test report

Execution date: October 13, 2026 (America/Chicago).

## Project and objectives

ReviewPilot ingests signed GitHub PR webhooks, queues immutable commit snapshots,
retrieves authorized diff context, validates structured AI findings, and exposes
reports only to active repository subscribers. Stage 2 configures the existing
workspace, implements gaps in the validated plan, executes tests, investigates
failures, and preserves evidence. Stage 1's [validated cases](test_cases.md) were
not edited or regenerated; their SHA-256 matches HEAD (see
[environment metadata](evidence/environment.json)).

**Validated-case verdict: 8 PASSED, 0 FAILED, 2 BLOCKED (10 total).** Both blocked
cases are the full PostgreSQL/Redis performance workloads. PT-002's isolated
boundary subtests passed, but that does not make the entire case pass. Approved
product-level timing verdicts remain Pending, as specified in the validated plan.
No confirmed application defect required a source-code change.

## Environment and tools

macOS 26.6.2 on arm64; existing `backend/.venv` Python 3.14.7 and pytest 9.1.1;
Node v24.19.0 and npm 11.17.0. Backend: FastAPI 0.142.2, Starlette 1.7.0,
httpx 0.28.1, SQLAlchemy 2.0.54, Pydantic 2.13.5, Celery 5.6.3, Redis client 6.4.0,
Psycopg 3.3.6, PyJWT 2.10.1. Frontend uses the established Node test runner,
TypeScript transpilation and real React server rendering. Build used Vite 5.4.21.
Exact installed versions are recorded in [environment.json](evidence/environment.json).

The existing manifests already contain the required testing dependencies; no
additional development library was necessary. `backend/pytest.ini` retains its
Python path convention and adds test discovery/opt-in performance marker.
`.vscode/settings.json` selects the established interpreter, backend pytest working
directory, and a synthetic test env example. [Execution instructions](README.md)
cover both offline and opt-in service workloads.

Isolation is installed in `backend/tests/conftest.py` before application imports:
inherited application credentials/configuration are removed; the real backend
`.env` is ignored; child processes have dotenv disabled; non-loopback socket
connections are rejected. Executed unit/integration tests use disposable SQLite
with real ORM/routes/transactions and synthetic HTTP transports for external
providers. Webhook dispatch is spied on; worker tests invoke the real task.
No GitHub action, production data write, deployment, commit or push occurred.
Temporary dotenv files remain usable by configuration tests.

The performance harness uses fixed dedicated loopback ports 55432 (PostgreSQL),
56379 (Redis), and 58000 (API), synthetic credentials, migrated schema, and the
isolated compose project `reviewpilot-stage2-tests`. It never accepts a production
URL. Its database truncation/Redis flush operations apply only to those dedicated
test resources. Docker is installed, but the daemon is unavailable; neither
`postgres` nor `redis-server` is installed locally. The explicit opt-in attempt
confirmed unavailable dedicated services and emitted BLOCKED skips. See
[Docker check](evidence/docker-availability.log) and
[performance attempt](evidence/performance-attempt.log).

## Requirement traceability and expected versus actual results

References below retain the section/requirement/page references in the validated
plan. Test files are relative to `backend/tests/` unless marked frontend.

| Case | Requirement traceability in project_requirements.pdf | Reused coverage and additional implementation | Expected and observed result | Verdict |
| --- | --- | --- | --- | --- |
| UT-001 | §4 R3 p2; §9 finding location p11 | `test_stage2_unit.py::test_ut001_complete_truncated_counts_and_deletion` | Complete patch returned `{1}`; truncated hunk and mismatched additions raised `context`; deletion-only returned empty set. All four matched. | PASSED |
| UT-002 | §4 R4 p2; §6 Output p4; §9 schema p11 | `test_stage2_unit.py::test_ut002_strict_outcome_contract` (10 variants), existing processor validation tests | Valid/consistent empty outcomes accepted; Critical severity, confidence 1.01, reversed lines, blank summary, traversal path, unknown field, provenance SHA/count mismatches all rejected by validation. | PASSED |
| UT-003 | §5 Security p3; §9 authorization p11 | Existing `test_clerk_auth.py` claim/signature tests; exact authorized-party/signed-email test in `test_stage2_unit.py` | Test RSA/JWKS accepted trusted identity; expired/wrong issuer/wrong azp/missing sid/pending/tampered tokens rejected. Invalid variants made only JWKS requests and no profile lookup. Signed-email valid token required no profile lookup. | PASSED |
| IT-001 | §4 R2/R7 p2; §5 Security/resilience p3; §9 ingestion p11 | Existing `test_github_webhooks.py` ingestion/dedup/head replay/filter/recovery/commit tests; independent-session dispatch observer in `test_stage2_integration.py` | 202 persisted Queued snapshot before publish; exact/new-delivery duplicates reused ID; new SHA created second row and replay did not roll head back; invalid signature 401/no writes; filtered events ignored; dispatch failure sanitized 503 retained row and redelivery republished it. | PASSED |
| IT-002 | §4 R3/R4/R6 p2; §5 injection/resilience p3; §9 commit/schema p11 | Existing `test_review_processing.py`; `test_it002_running_observer_and_provenance` (finding/empty variants) | Real task→processor→GitHub/provider adapters→ORM completed once; independent observer saw committed Running/start time at provider call. Persisted SHA, summary, findings, completion time, response ID and exact context hash/count matched. Duplicate delivery made no second provider call. Strict request model/schema, trusted instructions/untrusted input, store=false, no tools and token limit checked. | PASSED |
| IT-003 | §4 R8 p2; §5 injection p3; §9 failure p11 | Existing processing/task rollback tests; `test_it003_failures_through_real_pipeline_and_inbox` (5 variants); recording-outage supplement | Final head mismatch/missing patch failed before AI with snapshot/context; provider 429/invalid diff line/one-shot result flush failure made one AI call and failed with provider/output/persistence. All saved Failed/completed_at, no partial report, controlled exception/API error and unverified/null/empty report. Supplement proved failure-recording outage can strand Running. | PASSED |
| IT-004 | §4 R6 p2; §5 Security p3; §9 authorization p11 | Existing `test_review_inbox.py`; combined scope/cap/tie-order API test; frontend `review-inbox.test.mjs` | Missing auth 401; only active user subscriptions visible, B isolated, inactive R2 withheld; default cap exactly 100 from >100 seeded rows; limit=2 exact newest IDs including ties, 0/101 rejected 422. Legacy content withheld while stored Completed retained. Actual API rows rendered through real ReviewInbox with field mapping: verified findings/empty analysis, legacy unavailability, Queued/Running and Failed semantics correct. | PASSED |
| IT-005 | §4 R1 p2; §5 Security p3; §9 authorization p11 | Existing `test_monitored_repositories.py`; `test_it005_combined_replacement_preserves_other_user` | [10,20,20] became exactly 10/20, subscriptions bound to A's connection. Inaccessible [10,30] returned 403 without altering selection; B unaffected; [] cleared A only. Missing auth 401/disconnected 409. Metadata derived from GitHub fixtures, not client. | PASSED |
| PT-001 | §4 R2 p2; §5 Performance/resilience p3; §9 delivery p11 | `performance/test_performance.py::test_pt001_webhook_burst`, compose and bootstrap | Implemented 500 requests/20 clients/100 pairs with exact/new delivery duplicates; 30-second warm-up, three clean repetitions, actual API/DB/broker, no worker, independent outage run. Services unavailable: no burst, latency, throughput or contention result exists. | BLOCKED |
| PT-002 | §4 R3 p2; §5 Performance/resilience p3 | `performance/test_performance.py::test_pt002_worker_load` and four exact-boundary subtests; synthetic HTTP/bootstrap fixtures | Implemented three 100-job repetitions, 50 small/50 large, duplicate tasks, real concurrency=4 worker, 0.5-second provider fixtures, 0/30 findings and coherent provenance checks. Full workload blocked. Exact-byte/file-count checks executed successfully through real task/processor/provider/DB. | BLOCKED overall; boundaries PASSED |

Reused tests cover equivalent synthetic inputs (e.g. another distinct full SHA for
local mutable head or a localhost azp allowlist); new tests supply omitted exact
contract/boundary checks. Integration adapters, routing, authentication dependency,
ORM and transaction logic remain real. Only external HTTP and publication boundaries
are mocked in the offline suite. PostgreSQL locking/Redis delivery are reserved for
the blocked load harness rather than inferred from SQLite.

## Execution commands and genuine results

Commands were run from the indicated directory, using the established interpreter.
Redirected logs and JUnit XML contain the actual outputs. Exit 0 with skips does not
mean a blocked workload passed.

| Directory and command | Actual result | Evidence |
| --- | --- | --- |
| backend: `.venv/bin/python -m pytest -q --junitxml=../docs/testing/evidence/baseline.xml` | Existing coverage, after environment isolation: 292 passed, 0 failed; 12.55 s | [baseline.log](evidence/baseline.log), [XML](evidence/baseline.xml) |
| backend: `.venv/bin/python -m pytest tests/test_stage2_unit.py tests/test_stage2_integration.py -q --junitxml=../docs/testing/evidence/stage2-initial.xml` | Initial additions: 21 passed, 1 failed; 1.86 s. Failure investigated below. | [stage2-initial.log](evidence/stage2-initial.log), [XML](evidence/stage2-initial.xml) |
| backend: `.venv/bin/python -m pytest tests/test_stage2_unit.py tests/test_stage2_integration.py tests/performance -q -rs --junitxml=../docs/testing/evidence/stage2-retest.xml` | Final targeted retest: 27 passed, 2 BLOCKED skips; 2.27 s | [stage2-retest.log](evidence/stage2-retest.log), [XML](evidence/stage2-retest.xml) |
| backend: `.venv/bin/python -m pytest -q -rs --durations=15 --junitxml=../docs/testing/evidence/regression.xml` | Final full regression: **319 passed, 0 failed, 2 BLOCKED skips**; 13.68 s | [regression.log](evidence/regression.log), [XML](evidence/regression.xml) |
| backend: `REVIEWPILOT_PERFORMANCE=1 .venv/bin/python -m pytest -m performance -q -rs --junitxml=../docs/testing/evidence/performance-attempt.xml` | Actual availability attempt: 2 BLOCKED skips, 319 deselected; 0.80 s; fixed local DB/services unavailable | [performance-attempt.log](evidence/performance-attempt.log), [XML](evidence/performance-attempt.xml) |
| backend: `.venv/bin/python -m compileall -q tests/performance` | Succeeded with no output; compilation/collection do not establish runtime correctness of blocked load harness | Recorded environment harness validation |
| frontend: `npm test` | **28 passed**, 0 failed/skipped; 431.827292 ms runner duration | [frontend.log](evidence/frontend.log) |
| frontend: `npm run build` | TypeScript and Vite succeeded; 1,654 modules; Vite build 6.54 s | [frontend-build.log](evidence/frontend-build.log) |
| repository root: `docker info --format '{{.ServerVersion}}'` | Exit 1: Cannot connect to Docker daemon | [docker-availability.log](evidence/docker-availability.log) |

All pytest executions emitted one existing Starlette TestClient/httpx deprecation
warning. It is a dependency compatibility warning, not a failed assertion. No
assertion was relaxed to suppress it. Aggregate framework test counts include
regression tests beyond the ten validated cases and parametrized variants; they
must not be read as ten separate plan-case verdicts.

## Performance thresholds and measurements

Thresholds come directly from the proposed workload/budgets in Stage 1; they are
explicit provisional assumptions pending product SLO approval.

| Measurement | Proposed threshold | Actual full-workload result |
| --- | --- | --- |
| PT-001 healthy acknowledgement p95/p99 | ≤1 s / ≤3 s in all 3 repetitions; zero unexpected errors | BLOCKED; not measured |
| PT-001 ingestion throughput, lock contention, API CPU/RSS | Report actual throughput/resources; no invented CPU/memory budget | BLOCKED; not measured |
| PT-001 broker-outage acknowledgement | Sanitized 503 and durable Queued rows; reported separately, no end-to-end timing SLA | Offline functional recovery tests passed; real broker-outage load/timing BLOCKED |
| PT-002 all 100 jobs completion | ≤120 s after enqueue in all 3 repetitions | BLOCKED; not measured |
| PT-002 p95 Running→Completed by size | ≤5 s per size class in all 3 repetitions | BLOCKED; not measured |
| PT-002 queue→start, throughput, worker RSS/CPU/pool waits | Queue-start target unspecified; RSS has no acceptance budget | BLOCKED; not measured |

The following are **single local boundary diagnostics**, not warmed load
percentiles or product response-time claims. They include real task, processor,
HTTP adapters with immediate synthetic responses, and SQLite persistence; fixture
setup is excluded. Exact context sizes include JSON serialization overhead, and
rejection occurs before the provider call.

| Serialized UTF-8 bytes | Files | Actual lifecycle | Provider calls | Elapsed seconds | Functional verdict |
| --- | --- | --- | --- | --- | --- |
| 80000 | 40 | Completed | 1 | 0.055834 | PASSED expected acceptance |
| 80001 | 40 | Failed | 0 | 0.046204 | PASSED expected context rejection |
| 4000 | 40 | Completed | 1 | 0.043436 | PASSED expected acceptance |
| N/A (41 files rejected) | 41 | Failed | 0 | 0.041867 | PASSED expected context rejection |

[Boundary JSON files](evidence/) contain full measured precision. No throughput,
CPU/RSS, PostgreSQL lock/pool wait or queue delay is inferred from these durations.
The implemented load instrumentation records nearest-rank percentiles, full
request responses, process-tree RSS/averaged `ps` CPU, SQL timings, pool acquisition
inclusive of pre-ping, and sampled PostgreSQL lock-waiting counts. Samples can miss
short lock waits and instrumentation adds overhead. These outputs will exist only
after the blocked services run. Provider's 60-second timeout and broker's per-operation
socket settings are not review completion/end-to-end SLAs.

## Failure investigation, fixes and retesting

1. **TEST-001 — incorrect timestamp fixture, not an application defect.** The first
   IT-004 extension expected newly inserted equal-timestamp rows ahead of all seed
   rows. The reused seed intentionally sets several creation times into the next
   few seconds, so the API correctly returned those rows first. The failed assertion
   was `assert [r['id'] for r in rows] == expected[:100]` (first ID differed). Changed
   the extension's common timestamp to `max(existing created_at) + 1 second`.
   The exact 100-row cap and descending-ID tie-break assertions were retained.
   Before: 1 failure/21 passes. After: targeted 27 passes/2 blocked skips and full
   regression 319 passes/2 blocked skips. [Before](evidence/stage2-initial.log) and
   [after](evidence/stage2-retest.log) are preserved.
2. **ENV-001 — missing disposable performance services.** Docker daemon was stopped,
   and local PostgreSQL/Redis server commands were absent. The opt-in fixture's
   fixed service probe could not connect. Both full cases are BLOCKED, not failed
   application behavior and not passed tests. No production credentials/services
   were substituted. Start the dedicated compose project and validate the harness
   at runtime before claiming performance compliance.
3. **DOC-001 — stale monitoring documentation.** Backend README incorrectly said
   empty replacement returns 422. Existing code and the validated IT-005 tests
   establish 200 with removal of the current user's selections. Updated only those
   README sentences to describe actual behavior. Both the existing deselect/reselect
   test and combined A/B replacement test passed. No endpoint change was needed.
4. **Observed recovery limitation, not a new regression.** A deliberately injected
   result commit failure plus failure-recording commit outage left the durable
   claim Running, with no report/provenance/findings and a controlled persistence
   exception. The supplemental test passes because it verifies this limitation;
   it does **not** claim failure status was saved during the outage. Automatic
   stranded-Running recovery/leases are absent from the existing implementation.

Confirmed application source defects: **none in executed coverage**. Therefore
there is no application-code before/after fix claim. Changes were limited to test
isolation/configuration, coverage/harness, documentation and genuine evidence.
The original validated test file is unchanged.

## Remaining limitations and recommendations

- Start Docker Desktop and run the dedicated compose workload instructions in
  [README](README.md). Execute all three healthy repetitions and the separate outage
  run, inspect raw outputs, and update this report with actual measurements. The
  load harness is implemented and collected/compiled, but its service-backed
  execution is not validated on this machine.
- SQLite integration proves routes/adapters/schema/persistence interactions, not
  PostgreSQL race/lock behavior, migrated online schema operation, or Redis worker
  scheduling. PostgreSQL migration SQL has existing offline regression coverage;
  online migration is part of the blocked harness.
- Approve product acknowledgement/completion SLOs before treating provisional
  timing passes as requirement-level acceptance. Define queue-start target and
  memory budget separately if required. Synthetic 0.5-second provider fixtures
  do not forecast live OpenAI latency or GitHub rate limits.
- Existing lifecycle lacks a transactional outbox and worker leases. Commit/publish
  crashes can strand Queued rows; worker/failure-recording outages can strand
  Running rows. Retain operational/manual recovery guidance; adding recovery is
  beyond this assignment's safe targeted scope.
- No live Clerk/GitHub/OpenAI credential or production smoke test was attempted.
  Trusted identity/provider fixtures validate the specified contracts without
  asserting deployment health. Frontend verification is server rendering and
  TypeScript/build coverage, not an interactive browser session.
- Saved evidence contains only synthetic test identities/payloads. Machine hostname
  and local home/workspace prefixes were redacted; result counts, exceptions,
  timestamps, assertions and measurements are retained. No secrets or tokens
  from deployment configuration were recorded. [Evidence manifest](evidence/manifest.json)
  records SHA-256 digests of the saved artifacts.

## Supplementary Stage 3 browser testing — October 13, 2026

Computer Use evaluated the deployed Cloudflare Pages application in the Codex
in-app browser: **13 PASS, 0 FAIL, 6 BLOCKED** scoped checks. Actual authenticated
navigation, connection refresh, safe unsaved monitoring interactions, existing
authorized test-review details, sign-out, protected-page redirects and desktop/mobile
views were observed. See the [separate browser report](browser_test_report.md) for
exact steps, access/action constraints, issues and [genuine evidence](evidence/browser/).
These supplementary results do not revise the historical Stage 2 verdicts above
or upgrade PT-001/PT-002. No automated suite was rerun for documentation-only
changes. [Peer brief](peer_review_brief.md) and [feedback template](peer_feedback.md)
are prepared; genuine reviewing-team feedback is pending and Phase F has not begun.
