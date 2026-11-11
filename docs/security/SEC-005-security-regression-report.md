# SEC-005 — ReviewPilot Security Regression Assessment

Assessment date: November 10, 2026 (America/Chicago). Assessment only; no remediation or deployment.

## 1. Executive Summary

**Recommendation: Conditionally Ready.** The implemented controls materially address the three prioritized findings. No executed regression test failed. This is evidence for a controlled release after the verification and configuration gates below, not approval to deploy now.

| Conclusion | Count |
| --- | ---: |
| Resolved | 1 |
| Partially Resolved | 2 |
| Not Resolved | 0 |
| Not Verified | 0 |

SEC-F001 is **Partially Resolved**: live per-user GitHub authorization replaces historical subscription-only access, but production database contention and authorization changes during the final admission window remain incompletely verified. SEC-F002 is **Resolved for the original missing input/output secret-screening vulnerability**, subject to the explicitly limited supported patterns; this does not establish complete source confidentiality or implement every broader governance recommendation from SEC-001. SEC-F003 is **Partially Resolved**: streamed limits, durable deduplication and installation quotas are enforced, but PostgreSQL races and real worker recovery are unverified, and the original broader global-budget, origin-throttling and monitoring-work concerns remain.

Executed full backend suite: **433 passed, 0 failed, 5 skipped**. Frontend: **30 passed, 0 failed, 0 skipped**. Combined unique suite cases: **463 passed, 0 failed, 5 skipped**; all five skips represent blocked infrastructure coverage. The TypeScript/Vite production build passed. Four actual threaded security tests passed using SQLite transactions or isolated in-process scanners; three PostgreSQL race cases were skipped. These results do not prove multi-process PostgreSQL/Redis behavior or live cloud functionality.

Main release risks are unverified PostgreSQL synchronization/online migrations, dependence on Linux prefork hard limits and a separate Beat scheduler, authorization check-to-use windows, source content that pattern matching cannot recognize, and residual aggregate resource exposure. The next step is disposable staging verification and explicit acceptance or mitigation of those residual limits. No confirmed exploitable bypass was demonstrated in this assessment.

## 2. Assessment Scope and Methodology

### Baseline and environment

- Branch: `docs/sec-005-security-assessment`.
- Assessed commit: `15e4912c90577ab1e0d07659cdc75d014714640e`.
- Initial tracked/untracked working-tree status: clean (`git status --short` produced no entries). No branch change, pull, commit or push occurred.
- No applicable `AGENTS.md` was found in this repository or its ancestor directories. Read the root, backend and frontend READMEs, `docs/architecture.md`, `docs/review-processing.md`, testing guidance, SEC-001/002/003/004 reports and SEC-004 design notes. All requested security reports exist. The root README still describes an obsolete scaffold; architecture notes also retain pre-SEC-004 statements about absent recovery and older migrations. Actual source takes precedence.
- Host runtime: Python 3.14.7, Node 24.19.0, npm 11.17.0. Existing backend virtual environment reused; no dependencies installed.
- Installed backend: pytest 9.1.1, FastAPI 0.142.2, Starlette 1.7.0, SQLAlchemy 2.0.54, Alembic 1.20.0, Psycopg 3.3.6, Celery 5.6.3, Redis client 6.4.0, Pydantic 2.13.5, HTTPX 0.28.1. Requirements are pinned in `backend/requirements.txt`.
- Installed frontend: React/React DOM 18.3.1, Clerk React 6.17.6, React Router DOM 6.30.6, TypeScript 5.6.3, Vite 5.4.21, Vite React plugin 4.7.0. `npm ls --depth=0` completed successfully.
- `backend/pytest.ini` selects `tests`, adds the backend import path and registers the performance marker. `frontend/package.json` uses Node's built-in test runner and `tsc -b && vite build`; there is no browser E2E script or configured dedicated lint script.

### Safety and evidence

Inspected `backend/tests/conftest.py` before testing. At collection it removes inherited application credentials/configuration, uses synthetic loopback PostgreSQL/Redis URLs, prevents loading the real backend `.env`, disables inherited dotenv in subprocesses, and rejects non-loopback socket connections during tests. Fixtures use temporary SQLite databases, dependency overrides and HTTPX mock transports; dispatch is mocked or executed directly/eagerly. Configuration fixtures intentionally change only disposable process settings. No persistent environment configuration was edited.

The three opt-in flags for PostgreSQL, performance and visual preview were unset. Read-only listener checks found no listeners on dedicated PostgreSQL port 55432 or Redis port 56379. Isolation/provisioning of real services could not be established; their opt-in tests were left disabled. No Docker services were started, no production connection was attempted, and no live GitHub/OpenAI request was made. The historical testing README also says not to start Docker for its assignment.

Methods: static execution-path inspection; executed existing regression tests with assertion/fixture review; existing threaded transaction tests; configuration and offline migration review. No new tests or ad hoc exploit scripts were created. Evidence terminology:

| Classification | Meaning used here |
| --- | --- |
| Directly verified | Executed assertion or an inspected enforced path; the underlying environment is stated. |
| Partially verified | Implementation/limited tests support the property, with material untested conditions. |
| Not verified | No adequate execution or configuration evidence. |
| Failed verification | An executed check or inspected requirement demonstrably fails; not inferred from a skip. |

Application modules inspected include auth providers/dependencies; GitHub routes/access/service; monitored-repository routes/schemas; webhook routes/schemas/service; review queue/service/provider/results/tasks/routes/quotas; models, configuration, database and Celery setup; all eight Alembic revisions; frontend workspace/inbox and Pages proxy; relevant test assertions. Line references below are repository-relative at the assessed commit. No external provider documentation refresh, dependency advisory audit or cloud inspection was performed; conclusions concern this source and these executions.

Test logs/JUnit XML, the temporary production build and generated synthetic cross-component evidence are under `/tmp/reviewpilot-sec005/` for this local run. They are disposable, not additional repository deliverables. Five pre-existing evidence files overwritten by existing tests were backed up before execution and restored byte-for-byte afterward; the frontend cross-component test was rerun after backend completion against fresh generated data. Existing TypeScript build caches were also restored. The report is the sole intentional repository change.

## 3. Original Security Findings

| Finding ID | Original Severity | Description | Current Status |
| --- | --- | --- | --- |
| SEC-F001 | High | Private metadata and stored reviews accessible after GitHub access revocation | Partially Resolved |
| SEC-F002 | High | PR descriptions/diffs sent without secret screening; model echoes persisted | Resolved — supported pattern-screening scope |
| SEC-F003 | Medium | Webhook buffering before limits and insufficient aggregate review-cost controls | Partially Resolved |

SEC-001 actually contains additional findings SEC-F004–F010. They are not independently closed by this three-finding regression assessment. Related transport, governance and reliability concerns are included where relevant to release readiness.

## 4. Detailed Finding Verification

### SEC-F001 — GitHub access revocation

**Original vulnerability.** Stored active selections alone authorized private repository metadata and review history; disconnect, installation changes or individual permission loss could leave access behind.

**Implemented controls and code evidence.**

- Clerk is selected by configuration rather than hardcoded as the only provider. Protected routers require `CurrentUser`, backed by verified provider identity and local ownership: `backend/app/auth/dependencies.py:95`, `backend/app/github/routes.py:45`. Clerk verifies RS256, issuer, expiry, session identity and optional audience/authorized party: `backend/app/auth/providers.py:131`. OIDC remains supported intentionally.
- `backend/app/github/access.py:114` selects connected, credential-bearing connections through matching-user active subscriptions, reloads under row locks, and `:146` intersects selections with live GitHub user-token repository access. `:49` checks durable deletion, live installation availability/suspension and token rotation. App installation availability alone cannot grant a user repository access.
- `backend/app/reviews/routes.py:55` authorizes before the database query's ordering/limit; status, findings and history are returned only inside this authorized list. No independent review detail, status, finding, export or download route is registered in `backend/app/main.py`. Direct review-ID paths return 404, not a separate protected-object lookup. There are no review counts/pagination totals to leak. Discovery totals are filtered after signed removals (`backend/app/github/access.py:88`).
- Disconnect clears encrypted credentials and deactivates that user's selections atomically (`backend/app/github/access.py:18`, `backend/app/github/routes.py:217`). Installation switching deactivates previous selections in callback. Independently authorized peers retain their own grants.
- Signed installation events persist receipt/state atomically (`backend/app/webhooks/service.py:117`): deletion disconnects; suspend blocks; unsuspend only changes suspended connections; removals record deny entries and deactivate affected selections; additions lift the deny entry without reactivating selections. Every positive transition still requires live user authorization.
- Worker `backend/app/reviews/service.py:100` verifies a live connection/user grant before context retrieval, repeats the same connection/installation check before the provider, and holds the final grant lock through result persistence. Sticky quota owner excludes fallback across installations. Authorization-provider failures cannot authorize worker egress.
- Frontend `frontend/src/App.tsx:64` requests `no-store`; `:79` clears reviews on changed dependencies and failed polling and rejects stale effect completions. Disconnect `:305` clears repository state and remounts the inbox using the connection key (`:537`). Sign-in identity keys the workspace. Previously viewed information cannot be recalled from a user's memory or saved copies.

**Relevant test evidence.** `tests/test_sec002.py`: 13 passed, including valid access/no-store, disconnect/history retention, scoped signed deletion/idempotency, removal/addition, suspend/unsuspend, individual permission loss, direct ID and list scoping, peer access, revoked queued work, safe upstream failure, filtering before limit, and two independent-session revocation boundaries. Existing auth/GitHub/repository/inbox suites also passed in the complete run.

**Confirmed security properties.** Directly verified in offline HTTP/SQLite paths: disconnected users receive no protected lists, stale historical subscriptions alone are insufficient, signed removal prevents discovery/count leakage, unrelated users cannot read shared reviews, peers keep access, and revoked queued work makes no context or AI calls. Restoration does not independently restore user access.

**Unverified security properties.** Real PostgreSQL lock ordering/contention for callback/disconnect/webhooks/worker; actual GitHub token-refresh and permission propagation; browser disconnect races; strict revocation after quota reservation and before send. T012 commits revocation between stages using independent SQLite sessions; it is not simultaneous PostgreSQL row-lock contention.

**Remaining limitations.** `backend/app/reviews/service.py:128` commits its pre-AI grant check before provider screening and quota admission. The `before_send` callback at `:132` reserves usage but does not repeat live authorization. Scanner work or installation-lock waits can extend the interval in which revocation may occur before transmission. Final revalidation can discard output but cannot recall transmitted data. This check-to-use limitation is directly visible in code; no exploit timing or zero-window guarantee was established. API reads likewise depend on GitHub's permission view at check time. Frontend polling clears remotely revoked history at the next completed poll, not instantaneously; repository views refresh on their own lifecycle. No browser runtime proof was obtained.

**Final status: Partially Resolved.** The original subscription-only authorization defect is removed on inspected paths; distributed revocation semantics and the admission-window requirement are only partially verified.

### SEC-F002 — AI data protection

**Original vulnerability.** Unscreened PR descriptions/diffs reached OpenAI, and free-text model findings could persist credential echoes.

**Implemented controls and code evidence.**

- Context construction (`backend/app/reviews/service.py:60`) includes PR title/body, commit/base SHA and each file path/status/full patch. Added, removed and context lines all pass through the same boundary. Commit messages, full source blobs, RAG, discussions and repository descriptions are not used as AI context.
- The only external AI request is `backend/app/reviews/provider.py:22`. It bounds/decodes JSON, discovers and redacts every string and object key in two passes, checks expanded serialized size, and calls the accounting callback only after successful screening. HTTPX receives the sanitized `input`, separate trusted instructions, no tools, strict output schema, `store=false` and a 6,000-token cap. There are no alternative AI clients or automatic HTTP retries in application source.
- `backend/app/security/screening.py:31` supports GitHub/OpenAI token patterns, AWS access identifiers, Google API/Slack tokens, password/API-key/secret assignments, credential-bearing URLs, PEM private keys, Bearer/Basic values and signature/connection assignments. Assignment patterns are conservative medium-confidence heuristics. Overlapping matches merge; private-key blocks preserve physical lines/diff prefixes; the operation-local known-value set removes literal echoes across fields.
- Scanner bounds include 256 KB/string, 1 MB cumulative traversal, 512 matches/cache values, 10,000 nodes and depth 16. Invalid encodings/NUL, incomplete PEM blocks, unsupported YAML secret blocks and oversized/malformed inputs fail closed. Existing context limits are 80 KB, 40 files and 8,000 description characters.
- Provider output is structurally validated and recursively sanitized with the same input-secret knowledge (`backend/app/reviews/provider.py:76`). Summary, finding category/title/explanation/recommended action/path and response ID are covered. The task independently screens the full outcome/provenance before ORM assignment and atomic flush/commit (`backend/app/reviews/tasks.py:54`). No raw model envelope, prompt or diff is persisted on this pipeline.
- Authorized inbox responses screen historical and current metadata/report text independently (`backend/app/reviews/routes.py:74`); unsafe display fails with a generic 503. Unattested historical reports are withheld. Historical records are not rewritten.
- Controlled worker errors/log categories, hidden SQL parameters (`backend/app/database.py:18`), safe validation diagnostics and generic API wrappers suppress raw payload/exception content. Auth debug logs report only header validity, not its value. The application installs no body-logging middleware; external collector/debug settings are uninspected.

**Relevant test evidence.** `tests/test_sec003.py`: 57 passed. Assertions inspect real MockTransport request bodies, ORM values in `before_flush`, persisted rows, API responses, captured logs and formatted Celery eager tracebacks. Synthetic repeated-character credentials and explicit synthetic passwords/PEM material are used, not live credentials. Concurrent scanner/provider tests exercise independent operation-local state. Supported webhook actions traverse real screening and persistence with mocked external services.

**Confirmed security properties.** Directly verified for supported patterns: outbound descriptions, paths/status and all patch line types are redacted; multiline/overlapping/repeated secrets are removed; clean code remains usable; nested output is sanitized before writes; scanner/output/persistence failures do not save unsafe results; historical API text is sanitized without changing stored values; tested application logs do not contain canaries. Input-screening failure causes no provider send. Direct provider callers retain screening even when tests supply a no-op accounting callback.

**Unverified security properties.** Actual provider-side retention/processing policy, historical database/backups/log contents, host observability settings and secrecy of unrecognized data. No historical inventory or backfill was performed. No claim that every existing stored field is sanitized: webhook PR title/branch/URL metadata can remain raw in storage, and arbitrary DB readers bypass API screening. `ReviewFinding.supporting_evidence` exists in the model but is not part of generated `FindingResult` or the exposed inbox contract; no alternate model-generated nested persistence path was found.

**Remaining limitations.** False negatives include encoded/fragmented values, unusual syntax, unknown credentials, unlabeled passwords, PII and proprietary information. False positives can redact identifiers/examples and reduce review quality. Redaction may invalidate a path or expand a bounded field, causing failure rather than partial analysis. No sensitive-path deny policy or separate private-code egress consent was introduced; the original broader SEC-001 governance recommendations remain follow-up work. Legitimate private code still reaches the provider, and `store=false` alone does not establish its retention, regional or contractual settings. Historical plaintext and prior disclosures cannot be undone by read-time protection.

**Final status: Resolved for the missing pattern-based input/output screening vulnerability.** This conclusion is supported by enforced paths and executed payload/write/log assertions, not a general guarantee of data confidentiality or closure of SEC-F010 governance.

### SEC-F003 — Webhook security and cost protection

**Original vulnerability.** Public webhook bodies were buffered before size checks; distinct valid events could generate aggregate paid usage without sufficient admission controls. SEC-001 also identified global-budget, monitoring-work and request-rate exposure.

**Implemented controls and code evidence.**

- `backend/app/webhooks/routes.py:26` validates configured size, rejects oversized declared lengths before receive, rejects malformed/duplicate/conflicting size headers, and incrementally checks cumulative bytes before retaining each chunk. Missing or understated length cannot bypass the limit. Oversize returns 413. `:90` computes HMAC over the exact bounded raw bytes before event parsing. Unsupported events/actions return controlled ignored responses. `backend/app/main.py` adds no middleware that pre-buffers requests; upstream server/proxy buffering and chunk allocation remain outside this application proof.
- `backend/app/webhooks/service.py:21` looks up durable accepted delivery mappings, then canonical repository/PR/head identity; `:38` serializes ingestion on the repository row. Durable receipts, repository/PR uniqueness and `backend/app/models/review.py:20` / migration 0005's unique delivery and partial webhook PR/commit index guard duplicates. New commits/repos/PRs remain independent. Shared authorized users reuse the canonical review, not its entitlement.
- Identity deliberately excludes model/prompt/configuration version. No public rerun/config-version endpoint exists; changing configuration does not regenerate the same commit. This is a documented fixed canonical-review policy, not proof of configuration-sensitive reanalysis. Historical manual rows with null delivery IDs remain possible and are outside the partial unique index.
- `backend/app/reviews/quotas.py:21` uses installation owner upsert plus write lock, then PostgreSQL wall time, locked review state, prior-attempt check, fixed-window usage/active-lease counts and an immutable per-review attempt committed before the HTTP send. Owner IDs are sticky; shared installation users share budgets. Unavailable storage stops work. No Redis operations participate in quota admission; PostgreSQL is authoritative.
- Callback placement after screening prevents input rejection from consuming usage. Timeout/ambiguous/error sends conservatively retain the attempt; release changes only active-slot state. No automatic same-review paid retry exists, including forced status resets. Quota/concurrency denials become terminal Failed rather than indefinite Queued work.
- `backend/app/reviews/tasks.py:110` leases publication; queued rows remain durable and are eligible after lease expiry or dispatch failure. Recovery `:142` handles at most 100 queued/100 stale running rows per pass, failing abandoned Running work rather than replaying it. Beat schedules recovery every 60 seconds (`backend/app/celery_app.py:20`). Conditional Running-to-Completed plus atomic result persistence prevents a stale claim from committing a successful report.
- The 600-second paid lease assumes enforced 270/300-second soft/hard task limits under Linux prefork. Slots normally release immediately; abandoned attempts still consume quota. Redis is transport/result storage; PostgreSQL rows allow eventual publication recovery after broker service returns.

**Relevant test evidence.** `tests/test_sec004.py`: 49 passed, 3 skipped. Eight-thread SQLite final-quota-slot and duplicate-worker-claim tests use actual connections/transactions and barriers. Three PostgreSQL barrier races exist but were skipped. Other tests assert signed boundary intake, exact receive-call counts, persistent deduplication, owner isolation, quota denial/no HTTP, durable timeout accounting, slot expiry, stale-status recovery, dispatch/lost-message recovery, fresh-engine state and safe logging/storage failure. Existing webhook/task/migration suites passed.

**Confirmed security properties.** Directly verified offline: bounded retained body/exact signature bytes, semantic/delivery reuse, no repeated paid call for existing attempts, stable shared-owner quota, independent owners, conservative ambiguous failure accounting, safe quota-storage failure, and direct recovery logic using real SQLite writes with mocked publication. Durable schema and locking mechanisms are present by inspection.

**Unverified security properties.** PostgreSQL multi-process row-lock/upsert/unique-index races; live migration/backfill; Redis outage/restart/publication behavior; actual prefork termination and abandoned-slot timing. Fresh-engine SQLite tests prove storage survives engine recreation, not a deployed application/broker restart. Sequential slot expiry tests do not establish concurrent PostgreSQL admission. Performance workloads and edge/origin memory/latency budgets were not run.

**Remaining limitations.** No global cross-installation request or monetary budget, origin/edge application throttling, monitoring list-length cap, queue backpressure or broad intake-rate control exists. `backend/app/repositories/schemas.py:8` leaves list length unbounded; `backend/app/github/access.py:78` permits up to 1,000 discovery pages, potentially while holding authorization locks. Per-installation count quotas constrain local paid admissions, not total dollars, upstream GitHub/API/DB cost, multi-installation abuse or provider work continuing after client timeout. Epoch-window boundaries permit adjacent-window bursts. All workers must use consistent settings; larger backlogs need multiple recovery passes. Missing Beat or unavailable Redis delays recovery; database failure may strand state until service returns. Configuration-sensitive rerun/failure retry is unavailable; a new commit is the normal new opportunity.

**Final status: Partially Resolved.** Narrow SEC-004 controls are supported offline, but production atomicity/recovery and the original broader aggregate-resource criteria are not fully satisfied.

## 5. Security Regression Test Matrix

Rows group parameterized cases; totals belong to section 6 and must not be summed from this matrix. Test file paths below are relative to `backend/tests/` unless prefixed `frontend/`. “Passed” means the stated offline assertion passed, not its live-cloud equivalent.

| Test Area | Test Case | Expected Result | Actual Result | Status | Evidence |
| --- | --- | --- | --- | --- | --- |
| SEC-002 T001 | Private access, no-store | Live authorized user sees data | Authorized lists and headers asserted | Passed | `test_sec002.py::test_t001_current_access_and_no_cache` |
| SEC-002 T002 | Disconnect | No metadata/history via connection | Empty protected lists, credential cleared, history retained | Passed | `test_t002_disconnect_restricts_but_retains_history` |
| SEC-002 T003/T010 | Signed deletion, duplicate | Scoped durable revocation | Unrelated installation unaffected; duplicate no-op | Passed | `test_t003_t010_signed_installation_deletion_is_scoped_and_idempotent` |
| SEC-002 T004 | Removed/added repo | Removal filters data/count; addition needs reselection | Expected discovery total and deny behavior asserted | Passed | `test_t004_repository_removal_preserves_other_selection` |
| SEC-002 events | Suspend/unsuspend | Restoration requires live user permission | No data with empty live permission list | Passed | `test_suspend_and_unsuspend_require_live_user_access` |
| SEC-002 T005 | Individual permission loss | Active App alone insufficient | Protected lists empty | Passed | `test_t005_user_permission_loss_with_active_installation` |
| SEC-002 T006 | Cross-user ID/list | No bypass | Detail route 404, scoped list empty | Passed | `test_t006_review_id_cannot_bypass_user_scope` |
| SEC-002 T007 | Shared installation peer | Independent peer keeps access | Peer history available after first user's disconnect | Passed | `test_t007_shared_repository_peer_keeps_access` |
| SEC-002 T008 | Revoked queued job | No context/AI | Both call lists empty | Passed | `test_t008_revoked_queued_review_does_not_fetch_context_or_call_ai` |
| SEC-002 T009 | Provider outage | Safe denial | Generic 503, canary absent | Passed | `test_t009_provider_failure_exposes_no_data` |
| SEC-002 T011 | Filter before limit | Revoked rows excluded first | Authorized older row returned at limit 1 | Passed | `test_t011_filter_before_limit` |
| SEC-002 T012 | Revocation between stages | No egress/save after observed revocation | Both parameterized boundaries reject; late boundary had one prior AI call | Passed | `test_t012_revocation_during_worker_processing` |
| SEC-002 distributed | Concurrent real authorization changes | PostgreSQL locks serialize safely | No dedicated actual contention test executed | Not Run | SQLite stage-boundary tests cannot prove this |
| SEC-003 T001–T005 | Supported secret categories | Detect/redact synthetic credentials | 18 category parameters passed | Passed | `test_sec003.py::test_t001_t005_supported_categories` |
| SEC-003 T006 | Multiline/multiple/overlap | Complete line-preserving redaction | No synthetic material; disjoint matches | Passed | `test_t006_multiple_overlapping_repeated_and_multiline` |
| SEC-003 T007–T009 | Clean input / all source fields | Clean context preserved; secrets absent outbound | Real mock HTTP input inspected | Passed | `test_sec003.py` clean/source parameterizations |
| SEC-003 T010/T011/T015 | Echo/nested output/pipeline | Safe before flush and API | ORM hook, saved values and response checked | Passed | `test_t010_t011_t015_pipeline_screens_before_writes_and_api` |
| SEC-003 T012/T013/T014 | Scanner/output/persistence failure | No unsafe send/save/log | Three injected failures safely rejected | Passed | `test_t012_t013_t014_failure_is_closed_and_logs_safe` |
| SEC-003 T014 | Celery/provider error | No canary traceback | Actual eager traceback/log captured | Passed | `test_t014_provider_exception_does_not_reach_celery_traceback` |
| SEC-003 T016 | Direct provider / duplicate task | Central screening preserved | Mock outbound body safe; one task send | Passed | `test_t016_direct_boundary_and_duplicate_workflow` |
| SEC-003 T017 | Historical API | Safe display without backfill | Redacted API; original DB text retained | Passed | `test_t017_historical_reviews_sanitized_without_mutation` |
| SEC-003 T018 | Large/malformed/unsupported input | Fail closed | Existing malformed/budget cases rejected | Passed | `test_sec003.py` input-limit parameterizations |
| SEC-003 T019 | Revoked access | No history or worker egress | API empty; no context/AI | Passed | `test_sec003.py` revocation case |
| SEC-003 T020 | Concurrent secret isolation | No cross-operation cache sharing | Two actual eight-thread tests passed | Passed | `test_t020_concurrent_operations_keep_known_values_local`, `test_t020_concurrent_provider_calls_keep_input_output_secrets_local` |
| SEC-003 workflow | Opened/synchronize/reopened | Safe persistence/inbox and dedup | All three real mocked-service pipelines passed | Passed | `test_t015_t016_signed_webhook_to_safe_persistence_and_inbox` |
| SEC-003 diff lines | Added/deleted/context and PEM | All redacted | Outbound patches inspected | Passed | `test_added_deleted_and_unchanged_diff_lines_are_screened`, `test_private_key_in_serialized_diff_is_screened_before_provider` |
| SEC-004 T001/T004/T005 | Valid/exact boundary/signature | Exact cap accepted, invalid HMAC denied | Signed TestClient and receive assertions passed | Passed | `test_sec004.py::test_t001_t004_t005_signed_boundary`; webhook suite |
| SEC-004 T002/T003 | Declared/streamed oversize | Early/cumulative 413 | No receive or no later chunk read | Passed | `test_t002_declared_oversize_never_reads`, `test_t003_stream_stops_at_limit` |
| SEC-004 headers | Invalid/conflicting size | Safe 400 before read | Header parameterizations passed | Passed | `test_malformed_size_headers_rejected_without_reading` |
| SEC-004 T006/T007/T010 | Delivery/semantic/completed duplicate | One canonical review/no repeat publication | Persistent identity and payload replay assertions passed | Passed | `test_t006_t007_t010_duplicate_does_not_republish`, changed-payload case |
| SEC-004 T008/T009 | New head/repo/PR | Independent eligible identities | Distinct reviews asserted | Passed | `test_t008_t009_distinct_commits_repositories_and_prs` |
| SEC-004 T011/T018/T019 | Failed retry/timeout/recreation | Attempt retained; no repeat AI | Timeout and forced reset denied; fresh engine retains ledger | Passed | paid-retry and fresh-engine tests |
| SEC-004 T012/T013 | Available/exhausted quota | Admission or terminal denial/no HTTP | Ledger and worker failure asserted | Passed | durable-quota and worker-denial tests |
| SEC-004 T014 local | Simultaneous last slot | Exactly one admission | Eight-thread SQLite transactions pass | Passed | `test_sqlite_real_transactions_last_slot` |
| SEC-004 T014 PostgreSQL | Simultaneous last slot | Exactly one admission | Test skipped, disposable service not available | Blocked | `test_t014_postgres_last_quota_slot` |
| SEC-004 T015 PostgreSQL | Duplicate intake and paid claim | One row/one attempt | Test skipped, disposable service not available | Blocked | `test_t015_postgres_duplicate_reviews_and_paid_claim` |
| SEC-004 T016 PostgreSQL | Maximum active executions | One admitted at configured limit | Test skipped, disposable service not available | Blocked | `test_t016_postgres_concurrent_limit` |
| SEC-004 T016/T017 local | Release/expiry/stale worker | Capacity recovers without refund/replay | Direct database lifecycle assertions pass | Passed | concurrency-release and stale-running tests |
| SEC-004 worker claim | Simultaneous duplicate task | Exactly one processor execution | Eight-thread SQLite claim exclusion passes | Passed | `test_real_transaction_duplicate_worker_claim` |
| SEC-004 T020/T021 | Revocation and screening with quota | No unauthorized usage; safe input/output | Zero-reservation and sanitized payload/result assertions | Passed | `test_t020_revoked_access_never_reserves`, `test_t021_secret_protection_with_usage_accounting` |
| SEC-004 T022/T023 | Independent/shared owners | Independent budgets; shared users cannot bypass | Ledger and two-user real pipeline asserted | Passed | independent-owner and shared-budget tests |
| SEC-004 T024 | Publish failure / lost message | Durable eligible queued row recovers | Mock dispatch retried via recovery logic | Passed | `test_t024_recovery_without_github_redelivery`, lost-message case |
| SEC-004 T025 | Logs/storage outage | Safe denial and logs | Canary absent; no extra AI | Passed | safe-logging and quota-storage-outage tests |
| Functional limits | Exact 80,000/80,001 bytes, 40/41 files | Correct admission/failure | Four offline boundary tests pass | Passed | `performance/test_performance.py::test_pt002_exact_boundaries` |
| Real infrastructure PT001 | API burst and broker outage | Workload/recovery criteria | Opt-in fixture skipped | Blocked | `performance/test_performance.py::test_pt001_webhook_burst` |
| Real infrastructure PT002 | Prefork/DB/Redis workload | Real-process workload criteria | Opt-in fixture skipped | Blocked | `performance/test_performance.py::test_pt002_worker_load` |
| Crash timing | Kill worker during paid call | Hard kill precedes lease expiry | No dedicated hard-kill result available | Not Run | Requires disposable prefork test scenario |
| Browser/live cloud | Auth/connect/PR/results journey | Deployed workflow functions | No browser or cloud execution in SEC-005 | Not Run | Out of offline execution evidence |
| Frontend | Component/state/Pages proxy | Correct rendering, auth forwarding, safe errors | 30 tests passed | Passed | `frontend/tests/*.test.mjs` |
| Build | TypeScript/Vite | Production compilation succeeds | Build exit 0 | Passed | `/tmp/reviewpilot-sec005/frontend-build.log` |

## 6. Automated Test Summary

Commands below ran from `backend/` unless noted. Output was redirected to corresponding logs in `/tmp/reviewpilot-sec005/`. Cacheprovider was disabled to avoid unnecessary repository cache writes.

```text
.venv/bin/python -m pytest -q -ra --tb=short -p no:cacheprovider tests/test_sec002.py --junitxml=/tmp/reviewpilot-sec005/sec002.xml
.venv/bin/python -m pytest -q -ra --tb=short -p no:cacheprovider tests/test_sec003.py --junitxml=/tmp/reviewpilot-sec005/sec003.xml
.venv/bin/python -m pytest -q -ra --tb=short -p no:cacheprovider tests/test_sec004.py --junitxml=/tmp/reviewpilot-sec005/sec004.xml
.venv/bin/python -m pytest -q -ra --tb=short -p no:cacheprovider --junitxml=/tmp/reviewpilot-sec005/backend.xml
# From frontend/:
npm test
npm run build -- --outDir /tmp/reviewpilot-sec005/frontend-dist
npm ls --depth=0
# From repository root:
git diff --check
```

| Run | Passed | Failed | Skipped | Blocked interpretation |
| --- | ---: | ---: | ---: | --- |
| Targeted SEC-002 | 13 | 0 | 0 | None |
| Targeted SEC-003 | 57 | 0 | 0 | None |
| Targeted SEC-004 | 49 | 0 | 3 | Three PostgreSQL races |
| Complete backend, authoritative unique total | 433 | 0 | 5 | Three PostgreSQL races plus two real PostgreSQL/Redis workloads |
| Frontend, authoritative unique total | 30 | 0 | 0 | None |
| Combined unique test cases | 463 | 0 | 5 | Five blocked cases are the same five skips, not additional tests |

Targeted results overlap the complete suite and are not added to its totals. Frontend was executed twice: the final 30-case run followed backend completion to consume freshly generated inbox evidence; it is counted once. No collected backend/frontend case was omitted from the full runs. Beyond collected cases, three verification areas in the matrix were **Not Run**: actual authorization contention, dedicated paid-call hard-kill timing, and browser/live-cloud workflow. These are coverage areas, not a count of executable tests. No dedicated additional test was created.

Actual threaded security coverage: **4 passed, 0 failed** (two SEC-003 cache/provider isolation tests, SEC-004 SQLite last-slot race and SQLite duplicate worker claim). PostgreSQL threaded tests: **0 passed, 0 failed, 3 skipped/blocked**. The two skipped real-process workloads also leave PostgreSQL/Redis integration and performance unverified. Sequential denial/expiry tests and mocked identity-conflict retries are not counted as actual concurrency tests. SEC-002 stage-boundary revocation is also excluded from that total.

The complete backend run collected 438 cases and finished in 18.11 seconds; the final frontend run finished in approximately 0.33 seconds. One pre-existing Starlette TestClient/HTTPX deprecation warning appeared in each backend run. The build passed (1,654 transformed modules); Vite's informational warning reflected intentionally placing output outside the project. No dependency changes were made to suppress warnings. Offline PostgreSQL upgrade/downgrade SQL generation passed inside the backend suite; no online migration or database `alembic check` was run.

## 7. Cross-Cutting Security Assessment

| Scenario | Assessment and evidence |
| --- | --- |
| A — Revocation and queued/reserved reviews | Queued revocation is directly verified by SEC-002 T008 and SEC-004 T020, including zero attempts. Revocation between retrieval/AI/persistence stages is tested. A revocation after the pre-AI commit or during quota-lock waiting is not rechecked by admission; no test establishes prevention after an already reserved call. Discarding final results cannot undo egress. Treat this as a documented check-to-use limitation needing explicit race verification/policy, not a proved zero-window guarantee. |
| B — Screening and accounting | Directly verified: provider screening precedes `before_send`, and malformed input consumes no attempt (`test_failure_before_paid_boundary_consumes_no_usage`). After a paid send, output-screening/provider failures appropriately retain the attempt. No unsafe fallback or refund path exists. |
| C — Duplicate events and authorization | Canonical reviews are shared storage, but read authorization is recomputed per caller before query. A signed webhook duplicate response contains an ID, not a report; direct ID route is absent. Deduplication does not grant historical subscriptions new rights. Cross-user and filter tests passed. |
| D — Retry and protection | Repeated worker messages cannot claim Running/Completed/Failed rows. Forced reset of a paid review is blocked by its persistent attempt. Unpaid queued recovery still traverses live grant, screening and accounting. Same-commit failed reviews are not automatically retried; availability is traded for conservative cost accounting. |
| E — Shared installations | Per-user live grants and shared installation quotas are separate. Two-user tests verify no budget reset after disconnect. Sticky ownership prevents silently shifting a queued review to a different installation; that can conservatively fail work despite some other authorized installation existing. Shared canonical completion remains readable only after independent authorization. |
| F — Errors | Captured scanner/provider/quota/SQL failure tests contain no synthetic secret in application logs/tracebacks/responses. PostgreSQL failure stops admission; failure-recording outages can strand Running state until recovery. Host access/debug logs and cloud tracing are not verified. |

No additional high-severity interaction exploit was established. The significant unresolved interaction is the pre-AI authorization check being outside the screened/possibly contended paid-admission transaction. Existing tests do not settle the strict reserved-review revocation requirement. A future test should pause admission on a real installation-owner lock, revoke the only user grant in an independent transaction, release the lock, and assert the documented egress policy. Do not interpret T012's sequential stage hooks as that test.

## 8. Functional Regression Assessment

The existing backend mocked-service workflow remains functional. The complete suite includes 11 Stage 2 integration cases, 21 review-processing cases, 20 task cases, 42 webhook cases, 41 GitHub cases, 92 auth/Clerk cases and seven inbox cases, in addition to the focused security cases. These are component/integration executions with isolated storage, not a single deployed E2E run.

| Workflow segment | Observed evidence | Confidence/limit |
| --- | --- | --- |
| Clerk login and connection | JWT verification tests and callback/state/encrypted-token tests passed | Local JWT/provider fixtures; no hosted Clerk sign-in |
| Authorized repository discovery/monitoring | GitHub and monitored-repository suites passed | Mock GitHub HTTP with real route/ORM behavior |
| Signed event → deduplicated queued review | Webhook/SEC-004 tests passed | Real signing/parsing/database; mocked publication |
| Task → GitHub context → sanitized AI request | SEC-003 webhook pipelines for all supported actions passed | Task directly/eagerly executed; GitHub/OpenAI HTTP mocked |
| Structured safe output → atomic completed report | Output/ORM/API tests and zero-finding cases passed | SQLite, real validation and transactions; no Neon write |
| Authorized result → frontend findings | Inbox API tests and backend-generated IT004 evidence rendered by frontend tests passed | Cross-component data and static/component rendering |
| Cloud deployment / real Redis / browser | Not Run or infrastructure Blocked | No assertion of deployed functionality |

The frontend suites execute source-extracted functions/hooks in a VM, React server markup and Pages proxy handlers with mocked fetch. They meaningfully verify state/error handling and escaping but do not provide real browser scheduling, Clerk redirect or disconnect-race coverage. The production build validates compilation/bundling, not deployment correctness. Remote revocation visibility depends on polling/refresh; previously displayed data cannot be erased retroactively.

## 9. Production Readiness

### Readiness checklist

| Area | Evidence/status | Release requirement |
| --- | --- | --- |
| Authentication | Directly verified offline; live configuration Not verified | Exact Clerk issuer; appropriate `AUTH_AUTHORIZED_PARTIES`; audience if used; Clerk lookup key when required. JWTs are locally valid until expiry, without revocation introspection. |
| Authorization | Partially verified | Verify real GitHub user token/refresh and PostgreSQL contention; define/accept or tighten the admission-window revocation policy. |
| GitHub integration | Mocked flows pass | Confirm App contents/PR read grants, callback origin and signed installation lifecycle/repository events in staging. API/worker share the dedicated credential encryption key. |
| Webhook security | Directly verified application bounds/HMAC | Validate direct Render origin and Pages/edge body/connection/rate behavior; no blanket middleware body limit exists. |
| AI data protection | Supported pattern boundary directly verified | Establish repository egress eligibility and provider data policy; keep body/local-variable capture out of operational logs. |
| Quota enforcement | Offline ledger/ownership passes | Consistent quota/window/concurrency settings across all workers; accept per-installation count-based scope. |
| Concurrency | SQLite tests pass; PostgreSQL blocked | Execute three existing PostgreSQL races and authorization contention verification. |
| Database migrations | Linear revisions/offline SQL pass; online Not verified | Disposable PostgreSQL upgrade/backfill/rollback rehearsal with representative synthetic history. |
| Environment configuration | Validators inspected, production values Not inspected | Verify secrets and transport/access settings without exposing them. Public health is liveness only. |
| Worker reliability | Direct recovery logic passes; real-process semantics Not verified | Linux prefork with 270/300-second limits; separate Beat; real broker outage and hard-kill validation. |
| Logging | Captured application/Celery safe-error cases pass | Verify INFO security diagnostics reach deployed logs without enabling SQL parameters/request bodies/debug locals. |
| Deployment requirements | Source/instructions only | Coordinated schema/API/worker/frontend rollout and controlled staging checks; no mixed old/new workers. |

### Configuration and transport review

`backend/app/config.py:169` enforces integers from 1 through 2,147,483,647: `GITHUB_WEBHOOK_MAX_BODY_BYTES=1048576`, `AI_REVIEW_QUOTA_LIMIT=100`, `AI_REVIEW_QUOTA_WINDOW_SECONDS=86400`, `AI_REVIEW_MAX_CONCURRENT=2`. Zero does not disable a control; invalid values fail closed. Maximum accepted values can nevertheless make practical limits ineffective; choose intentionally small deployment values. Secrets/settings are loaded lazily, so a healthy `/health` does not prove worker/auth/GitHub readiness.

Required service configuration includes PostgreSQL `DATABASE_URL`, Redis `REDIS_URL`, Clerk issuer/provider and applicable audience/party/lookup key, GitHub App private key/client credentials/callback/webhook secret plus **`GITHUB_USER_TOKEN_KEY` shared by API and workers**, and worker OpenAI key/explicit model/bounded timeout. Production secrets were neither read nor printed. Database URL validation enforces PostgreSQL syntax, not TLS policy; Redis permits both `redis://` and `rediss://` and does not require authentication. This is confirmed permissive configuration, not evidence that the deployed services are insecure. Neon transport verification and private/TLS/authenticated Redis configuration must be checked in the deployment environment. The Pages proxy uses a fixed HTTPS Render origin, strips cookies, forwards bearer auth, rejects redirects/non-JSON and sets no-store; unit tests passed. It does not establish Render/Cloudflare security settings or broker reachability.

### Database and deployment dependencies

Revision chain is linear: `0001` baseline → `0002` schema → `0003` auth identity → `0004` authorization state → `0005` delivery/semantic uniqueness → `0006` analysis provenance → `0007` encrypted user credentials/revocation receipts → `0008` usage ledger/recoverable dispatch. No branch/head inconsistency was found by revision inspection.

Migration 0007 adds nullable encrypted credentials and leaves old connections unable to authorize until reconnect. Migration 0008 adds nullable owner/dispatch columns, installation lock owners, immutable attempts and durable delivery mappings, with indexed owner/time/lease and review lookups. It backfills mappings from previously unique non-null delivery IDs. Historical reviews/manual duplicates are preserved; no broader uniqueness constraint is retrofitted. No cost history is invented. Nullable additions are compatible with old records, but old application processes cannot enforce the new controls.

Offline SQL generation verifies syntax/table presence and reversal, not successful execution on populated PostgreSQL, query plans or migration/model drift. `test_models.py:168` checks generated statements but does not rehearse a real migration with data. ALTER TABLE locking and the delivery backfill can block or take time proportional to history. Downgrading drops usage and revocation state; migration rollback is not an innocuous operational undo. Use a paused/drained coordinated rollout and rehearse forward migration/rollback implications first. No migration was applied here.

Deployment requires pausing intake, draining/stopping old workers, applying the authorized schema through 0008, matching API/worker keys and quota configuration, starting Linux prefork workers plus one separate Beat scheduler, then enabling intake and the matching frontend. Verify internal Redis/database connectivity, owner-slot expiry and controlled recovery. Documentation alone does not prove those services exist or that Render runs the expected pool/limits. The repository has no complete active infrastructure blueprint proving coordinated startup. Cloudflare frontend build/route packaging and fixed API origin also need environment verification.

**Decision: Conditionally Ready.** No confirmed blocker requiring an immediate code fix was established by executed tests. However, release must wait for real PostgreSQL/worker verification, transport/configuration confirmation and explicit decisions on egress, revocation freshness and remaining aggregate-resource limits. A successful offline suite is insufficient to waive these gates. This is not an unconditional production-readiness attestation.

## 10. Residual Risk Register

Severity describes plausible impact plus current evidence, not an observed incident. “Gate” is a verification/acceptance condition, not an assertion of a discovered exploit.

| Risk ID | Description | Severity | Evidence | Recommended Action | Deployment Blocker |
| --- | --- | --- | --- | --- | --- |
| R01 | PostgreSQL atomicity, lock contention and online migration unexecuted | High assurance gap | Three skipped races; SQLite cannot establish PostgreSQL behavior | Run existing races and migration rehearsal in disposable PostgreSQL; inspect deadlock/failure outcomes | Yes — verification gate |
| R02 | Admission can wait after last live authorization check; remote revocation propagation also races | Medium confidentiality risk | `reviews/service.py:128–138`; callback only reserves usage | Test revocation during quota contention; decide freshness contract and tighten enforcement if contract requires it | Yes — resolve/accept policy and verification gate |
| R03 | Abandoned concurrency capacity assumes hard-killed prefork tasks; Beat required for queued/status recovery | Medium reliability/cost risk | `reviews/tasks.py:20,110,133`, `reviews/quotas.py:16`, `celery_app.py:20` | Verify Linux prefork limits, separate Beat, paid-call kill and Redis outage/restart | Yes — deployment/verification gate |
| R04 | Pattern false negatives and authorized private code still leave the system | High potential confidentiality impact; no leak observed | Scanner rules and provider input; no path/consent enforcement | Approve eligible repository/data policy and provider handling; exclude sensitive repositories if policy unmet | Yes — egress eligibility/policy gate; scanner alone cannot close it |
| R05 | No global monetary/admission cap, origin throttling, monitoring length cap or queue backpressure | Medium availability/cost risk | `main.py`, `repositories/schemas.py:8`, `github/access.py:78`; per-installation ledger only | Bound controlled-release exposure with operational budget/rate controls or explicit limited-release acceptance; prioritize origin/monitoring work | Conditional — acceptable only for deliberately limited exposure |
| R06 | Historical records/source metadata/backups may retain sensitive plaintext | Medium retention risk | Read-time sanitizer; historical test explicitly retains DB value | Set retention/incident policy; separately authorize inventory/remediation if needed | No blanket blocker; actual sensitive history may change eligibility |
| R07 | Production TLS, Redis authentication/isolation, Clerk parties and collector settings unverified | High potential impact, configuration unknown | Config accepts plaintext Redis and optional client binding; no cloud access | Verify deployment values/transport/privilege and safe logs without revealing credentials | Yes — configuration gate |
| R08 | Concurrency/temporary provider failures are terminal for same commit; model changes do not regenerate it | Low availability/operability risk | Attempt/dedup logic and controlled errors | Document manual-review path; design authorized bounded rerun only if needed | No |
| R09 | False positives or scanner expansion reject legitimate context; prompt injection/model errors persist | Low–Medium review-quality risk | Bounded heuristics, strict validation and untrusted instructions | Keep advisory human review; evaluate representative synthetic inputs | No |
| R10 | Unbounded ledger/receipt history and growing authorization pagination | Low current-scale operational risk | No retention/pruning; bounded per-pass recovery, many-page grants | Observe query/queue latency and plan retention/index review as volume warrants | No |
| R11 | Browser disconnect/poll timing and live cloud journey not executed | Medium assurance gap | Component VM/server-render tests only | Perform controlled browser/staging verification, including pending-request/disconnect behavior | Yes — controlled rollout validation gate |

## 11. Recommended Follow-Up Actions

### Must satisfy before deployment

1. Provision verified disposable PostgreSQL/Redis separately; run the existing three `test_sec004.py` PostgreSQL races and two real-service workloads using their documented opt-in harness. Do not point them at shared/production data: the performance harness truncates its dedicated DB and flushes its dedicated Redis. Add any missing authorization-contention and paid-call hard-kill tests in a separate implementation task, not this assessment.
2. Rehearse migration through 0008 with synthetic legacy rows, verify constraints/backfill and credential-reconnect behavior, and measure lock duration. Validate process/broker restarts and both pre-send and post-reservation crashes with Linux prefork and Beat. Confirm no old worker can bypass accounting.
3. Resolve the authorization freshness/admission-window decision, eligible-private-repository egress/provider policy, and controlled-release acceptance or mitigation of original global/rate/monitoring exposure. If the required policy disallows transmission after a known committed local revocation, implement and verify the missing admission-boundary protection in a separate task before release.
4. Verify deployment secrets/configuration parity, database transport, Redis isolation/TLS/authentication, Clerk issuer/authorized parties, GitHub event subscriptions and safe logging. Then perform a controlled staging browser journey using synthetic PR content and mocked provider interaction. Any paid/live-cloud validation requires separately authorized execution; none occurred here.

### Should fix soon

- Bound monitoring input and upstream pagination work; apply practical origin/rate/resource controls consistent with limited MVP exposure. Track fixed-window usage and safe quota/concurrency failure codes.
- Update obsolete root/architecture/review-processing documentation to the actual credential, migration and recovery design; document same-commit failure/manual handling accurately.
- Establish retention and incident procedures for historical report/source metadata and backups; prioritize separately authorized secret inventory only where justified. Keep provider/body/local-variable capture disabled in operational instrumentation.

### Optional future improvements

- Add configuration-aware, explicitly authorized bounded reruns if product requirements demand reanalysis after model/prompt changes.
- Evaluate representative scanner precision/recall and data-policy enforcement as repository types expand; do not claim entropy/format heuristics guarantee confidentiality.
- Introduce richer budget analytics or additional monitoring infrastructure only when measured scale/exposure warrants it. Existing controlled failure logs are a useful MVP baseline.

After the gates pass, a limited rollout should validate synthetic signed intake, one complete authorized review, valid zero-findings completion, cross-user denial, revocation, quota exhaustion, duplicate delivery, safe failure and recovery. Observe 413s, quota denials, queued/running age and safe error categories. Record actual results; no deployment or follow-up remediation is part of SEC-005.

## 12. Final Security Assessment

1. **SEC-F001: Partially Resolved.** The stale-subscription read defect is addressed and offline revocation tests pass; PostgreSQL races and the reserved/admission-time revocation requirement remain incomplete.
2. **SEC-F002: Resolved within supported pattern-based screening.** Real outbound-payload, before-write, historical-response and safe-log tests support the core remediation. Broader confidentiality, historical cleanup and private-source/provider governance are not established by that status.
3. **SEC-F003: Partially Resolved.** Streaming limits, durable deduplication, sticky installation quotas and direct recovery pass offline. PostgreSQL/worker runtime guarantees and broader original aggregate-resource requirements remain open.
4. **Workflow functionality:** passed backend mocked-service integration, frontend component/proxy tests and production compilation; browser/live-cloud/real-broker E2E is unverified.
5. **Test adequacy:** strong for supported offline boundaries and failures; insufficient for distributed atomicity, real crash timing and deployed configuration. Five blocked collected tests remain explicitly skipped.
6. **Controlled deployment readiness: Conditionally Ready**, after section 11 gates. There is no unconditional deployment recommendation.
7. **Next action:** conduct the isolated infrastructure and revocation-admission verification, resolve policy/configuration gates, then reassess limited-release readiness. Do not silently close findings from historical implementation reports.

Final scope confirmation: this assessment intentionally creates only `docs/security/SEC-005-security-regression-report.md`. No application source, existing tests, dependencies, lockfiles, schema/migrations, persistent environment variables or infrastructure configuration were modified. Existing test-generated evidence and TypeScript caches were restored; temporary run output remains outside tracked source. No production access, live AI call, GitHub PR modification, commit, push, PR creation or deployment occurred. SEC-005 stops here.
