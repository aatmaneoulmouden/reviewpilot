# REQ-003 · Real-service security, recovery, and performance verification

## 1. Executive summary

**Partially Verified.** On November 11, 2026, disposable PostgreSQL and Redis services passed review uniqueness, quota contention, migration, outage and prefork recovery checks. The local signed webhook workflow completed 60 mixed-size reviews with mocked GitHub and OpenAI responses. Clerk verification used locally signed JWTs and mocked JWKS. Hosted identity, infrastructure security and the policy for revocation immediately before AI transmission remain open.

## 2. Assessment environment

| Component | Assessment environment |
| --- | --- |
| Source baseline | `382faf64827afbdc865214610e44d4b5a4145a22`, plus the REQ-003 working-tree changes |
| Python / Celery | Python 3.14.7, Celery 5.6.3, local macOS ARM64 processes |
| PostgreSQL | 16.15, disposable Docker Compose container, `127.0.0.1:55432`, database `reviewpilot_test`, PostgreSQL data directory on tmpfs |
| Redis | 7.4.12, disposable Docker Compose container, `127.0.0.1:56379`, database 0, RDB and AOF disabled |
| Celery | JSON broker/result data, prefetch 1, four prefork processes, default early acknowledgment, no application-level review retry, 270 s soft and 300 s hard review limits, Beat every 60 s |
| Deployment and external access | Dedicated staging, GitHub App and Clerk resources were unavailable for this run. All input, identities, patches and provider responses were synthetic. |

The Docker project did not exist before provisioning. PostgreSQL started with zero public tables and Redis with zero keys. The workload fixture compares the PostgreSQL system identifier and Redis run ID with the configured Compose containers before performing mutations. The subprocesses use fixed loopback connection strings, a minimal environment with dotenv disabled, and synthetic credentials and HTTP transports. Docker provides the local services for this run because equivalent isolated native services were unavailable.

From the repository root, start the checked-in disposable stack. From `backend/`, run the suites with the fixed local configuration. Run against a newly provisioned test project with no other tests or applications using it. The workload suite truncates its test tables, clears its Redis DB, and stops and restarts its Redis container.

```sh
docker compose -f backend/tests/performance/compose.yaml up -d --wait
cd backend
mkdir -p /tmp/reviewpilot-req003-evidence
env -i PATH="$PATH" LANG=en_US.UTF-8 REVIEWPILOT_SECURITY_POSTGRES=1 \
  REVIEWPILOT_PERFORMANCE=1 REVIEWPILOT_TEST_EVIDENCE_DIR=/tmp/reviewpilot-req003-evidence \
  .venv/bin/python -m pytest -q -ra --junitxml=/tmp/reviewpilot-req003-evidence/backend.xml
cd ..
docker compose -f backend/tests/performance/compose.yaml down --volumes
```

The macOS harness selects Billiard's fork start method explicitly. The initial macOS spawn run failed in Celery's task tracer before task execution. This test-only adjustment lets the mock transports and task registry be inherited. The application worker launch and task limits stay unchanged.

## 3. Architecture verification

```mermaid
flowchart LR
  Sender[Synthetic signed webhook] --> API[FastAPI process]
  API --> DB[(PostgreSQL)]
  API --> Queue[(Redis)]
  Beat[Celery Beat] --> Queue
  Queue --> Worker[Celery prefork]
  Worker --> DB
  Worker --> GitHub[Mock GitHub HTTP]
  Worker --> AI[Mock OpenAI HTTP]
```

Intake authenticates the signed, bounded request body, commits semantic review and delivery identity, then leases and publishes the review. A conditional update moves Queued to Running. Before any provider invocation, the worker screens context and commits a durable per-installation attempt. It releases the concurrency slot after invocation, retains usage, and commits screened results and provenance atomically. Beat republishes eligible Queued rows and marks stale Running rows Failed. This is the current behavior in `app/webhooks`, `app/reviews`, and migrations through `0008`. The root README and older architecture notes describe earlier revisions.

## 4. PostgreSQL concurrency results

Three eight-thread races passed with independent sessions. The ingestion race persisted one review for one repository, PR and head even with eight different delivery IDs. The same review admitted one durable paid-attempt claim. Separate last-slot and maximum-concurrency races each admitted one of eight contenders. The tests exercise repository row locking, the quota owner upsert and update, the locked review read and per-review attempt uniqueness. Quota counts use database time after the owner lock.

The legacy migration test exercises the partial unique index by attempting to add a second webhook identity for the same PR and commit. The rollback test forces SQLSTATE `23505` after flushing the attempt and sticky quota owner, then observes no partial reservation in a new session and successfully reserves the slot. Explicit PostgreSQL deadlock or serialization-failure injection was not run. Production code has no explicit retry loop for those errors. Failed admission must roll back with the session or task failure path.

The concurrent grant scenario uses a separate process for the worker, a synthetic comparison gate, and a separate transaction that commits installation deletion before the worker's pre-AI check. The stale session reload, provider call count, attempt ledger and terminal error distinguish committed authorization from stale ORM state.

## 5. Redis and Celery recovery results

The first Redis outage run exceeded the webhook client's 10 s deadline. Celery's Redis result subscription has a reconnect policy separate from broker publication. REQ-003 sets zero result-backend reconnect retries per operation and retains existing socket timeouts, broker policy and result handling. The revised real-service test asserts sanitized 503 within 7 s, committed Queued rows, and republication on redelivery after Redis returns. The measured refusal path does not characterize a network blackhole.

The recovery harness terminates the process group it created after observing a mock provider call and a committed unreleased attempt. It starts a replacement worker and separate Beat process. It ages synthetic timestamps past the 600 s lease and 900 s stale thresholds, then lets the actual 60 s Beat schedule recover the rows. The original review became Failed/abandoned with no second invocation. Pending work completed and released its slot after the scheduled recovery, 61.50 s after the kill.

## 6. Migration verification

A separate disposable PostgreSQL schema starts at `0006`. It contains a bound user, disconnected installation, inactive private repository selection, PR with a newer head, completed and failed reviews, a retained finding and a historical same-commit row without a delivery or provenance. A synthetic removal record is added at `0007` before applying `0008`.

Assertions cover original IDs, access relationships, commit SHAs, existing provenance JSON, failed status, finding ownership, receipt backfill, attempt indexes and foreign keys, webhook uniqueness and an initially empty attempt ledger. The downgrade to `0007` and re-upgrade preserve the fixture history. In a populated deployment that downgrade discards quota and attempt history, dispatch leases and the new receipt ledger. Downgrading `0007` also discards encrypted credentials and revocation records. Legacy connections without an encrypted user token require reconnect. Rehearse locking duration on production-sized synthetic data and coordinate API/worker rollout before applying these changes outside the sandbox.

## 7. GitHub and Clerk integration results

- GitHub HTTP mocks exercise installation state, selected repositories, user permission loss, current scope, cross-user denial and report access after revocation. The signed webhook and worker paths use real local infrastructure where indicated below. Hosted App installation, OAuth redirects, GitHub-origin webhook delivery, App permission scope and upstream revocation propagation are blocked pending approved sandbox resources.
- Clerk tests exercise RS256 signature and JWKS key rotation, issuer, expiration, optional audience and configured authorized party, local identity mapping, invalid token rejection and protected API behavior. Frontend component tests exercise authenticated calls, callback state, scoped results and clearing stale data. Hosted sign-in, real session expiry, logout propagation and browser rendering against staging remain blocked. Local JWT verification is validity-based and the adapter does not introspect live session revocation.
- Access is checked before diff retrieval, before AI preparation and before persistence. Report reads use the caller's live GitHub grant and active selection. The pre-AI check ends before provider screening and quota admission. A revocation committed after that check can leave an authorization gap before the HTTP call. A later result rejection cannot retract transmitted data. Recommend requiring a current grant after quota lock contention and before handing the request to the transport, and defining whether a known local revocation or grant acquisition wins when the operations overlap. Remote permission propagation and already transmitted requests need separate policy treatment. No stricter egress policy was assumed.

## 8. Security configuration review

| Surface | Evidence and open checks |
| --- | --- |
| Browser, Pages, Render | Checked-in Pages proxy targets HTTPS and marks API responses `no-store`. Hosted TLS negotiation, certificate policy, ingress exposure, origin rate limits and proxy buffering are unverified. |
| PostgreSQL | SQLAlchemy preserves driver URL options and hides SQL parameters. App config does not enforce a TLS mode. The local session reported read committed isolation and TLS disabled. Hosted TLS and certificate verification, network ACLs, encryption at rest and backups are unverified. |
| Redis / Celery | Configuration accepts `redis://` and `rediss://`. The local instance reported TLS port 0, no RDB save schedule and AOF disabled. Hosted TLS peer verification, authentication and network exposure are unverified. Broker payloads contain review identifiers. |
| Secrets | Application secrets come from environment configuration. GitHub user credentials are encrypted with a dedicated Fernet key. Test values are synthetic. Hosted secret inventory, key rotation and access controls are unverified. Credential replacement needs coordinated handling of existing ciphertext. |
| GitHub / Clerk | External adapters target HTTPS and disable redirect following. GitHub uses App and user-scoped checks. Actual App grants, staging callback URLs, Clerk client binding and issuer settings are unverified. |
| AI / retention | Requests target HTTPS, use bounded screened context and set `store=false`. Provider-side retention and abuse-monitoring rules, training/data-use configuration, residency and contractual agreements remain unverified for the deployment. No provider account setting was inferred from a request field. |
| Logging / storage | Tests exercise sanitized failure categories, token/source exclusions and screened output. Hosted APM/body capture, log access and retention, report retention and backups are unverified. |

## 9. Performance SLOs

Initial proposed local benchmark targets, pending acceptance. Size uses serialized UTF-8 review context and changed-file count. Small is up to 8 KB and 5 files, medium is above either small bound through 40 KB and 20 files, and large is above either medium bound through 80 KB and 40 files. Fixtures are 4,000 bytes / 1 file, 30,000 bytes / 15 files and 79,500 bytes / 40 files. KB here denotes 1,000 bytes.

Acknowledgment is client send to HTTP response on loopback. Queue wait is the stored row-creation timestamp to claim. Startup is client webhook send to claim, which includes intake and dispatch. Completion is row creation to terminal persistence. Processing is claim to terminal persistence. Measurements use nearest-rank percentiles. Local client and worker share a wall clock, while PostgreSQL timestamps come from the Docker VM. Startup and queue wait include timing proxy and clock alignment error. Mock AI has a fixed 0.5 s delay. The workload tests set the installation concurrency cap to four to match the four prefork processes. The restart test uses a one-slot cap to verify lease expiry. The application default is two. No actual GitHub, Clerk, WAN or OpenAI response time is represented.

| Metric | Proposed Target | Measured Result | Sample Size | Status |
| --- | --- | --- | --- | --- |
| Webhook acknowledgment, burst | p95 ≤ 1 s, p99 ≤ 3 s | p50 188 ms, p95 289 ms, p99 381 ms | 1,500 requests | Passed |
| Queue wait, small | p95 ≤ 12 s | p50 3.588 s, p95 8.647 s | 20 reviews | Passed |
| Queue wait, medium | p95 ≤ 12 s | p50 4.133 s, p95 8.656 s | 20 reviews | Passed |
| Queue wait, large | p95 ≤ 12 s | p50 4.141 s, p95 9.238 s | 20 reviews | Passed |
| Startup, small | p95 ≤ 13 s | p50 3.590 s, p95 8.649 s | 20 reviews | Passed |
| Startup, medium | p95 ≤ 13 s | p50 4.138 s, p95 8.658 s | 20 reviews | Passed |
| Startup, large | p95 ≤ 13 s | p50 4.143 s, p95 9.240 s | 20 reviews | Passed |
| Completion, small | p95 ≤ 13 s | p50 4.178 s, p95 9.271 s | 20 reviews | Passed |
| Completion, medium | p95 ≤ 14 s | p50 4.763 s, p95 9.280 s | 20 reviews | Passed |
| Completion, large | p95 ≤ 15 s | p50 4.941 s, p95 9.882 s | 20 reviews | Passed |
| Active processing, small | p95 ≤ 5 s | p50 0.612 s, p95 0.808 s | 20 reviews | Passed |
| Active processing, medium | p95 ≤ 5 s | p50 0.626 s, p95 0.925 s | 20 reviews | Passed |
| Active processing, large | p95 ≤ 5 s | p50 0.658 s, p95 0.967 s | 20 reviews | Passed |
| Unexpected terminal failure, healthy mixed burst | < 1% | 0/60 (0.0%) | 60 reviews | Passed |
| Broker-down webhook response | Maximum ≤ 7 s | p50 25.7 ms, max 28.8 ms, all 503 | 5 requests | Passed |
| Beat recovery after worker loss, synthetic row aging | ≤ 75 s from process kill | 61.50 s | 1 restart | Passed |

PT-001 sent three batches of 500 requests with up to 20 client threads. Each batch had 100 accepted and 400 duplicate responses, and persisted 100 review rows. Throughput was 96–99 requests/s. Peak sampled PostgreSQL lock waiters were 14. Client-observed SQL statement p95 ranged from 119.3 to 121.8 ms across the three bursts, including lock waits. PT-002 delivered 600 task messages across three batches of 100 logical reviews. All 300 reviews completed with 300 provider calls. Batches finished in 15.80–15.89 s, with SQL statement p95 of 3.2–3.4 ms. PT-002 publishes the size bands in order, so queue times from that run also reflect arrival position. The paired workload interleaves the three bands and excludes one warm-up review.

Proposed staging objectives for an eligible, within-quota workload are acknowledgment p95 ≤ 1 s, admission-to-claim p95 ≤ 30 s, startup p95 ≤ 35 s, and completion p95 ≤ 60/90/150 s for small/medium/large PRs. Propose an unexpected terminal failure rate below 1% over a 30-day window and stale-running terminal recovery within 20 minutes of a worker crash. Confirm or adjust these objectives after staging measurements with approved dependencies and representative load. Staging sample size is zero and no hosted verdict was assigned.

## 10. Regression test results

The requirement scenarios are tracked separately from test-runner cases. Some scenarios share one test, and several rely on existing regression coverage. A hosted requirement is assessed in its hosted environment where applicable.

The final backend run recorded **478 passed, 0 failed, 0 skipped**. Frontend recorded **30 passed, 0 failed, 0 skipped** and the production build succeeded. The 25 requirement scenarios recorded **23 passed, 0 failed, 0 skipped, 2 blocked and 0 not run**. The requirement counts are separate from the test-runner totals. The test runner emitted an existing Starlette test-client deprecation warning. The commands in section 2 reproduce the backend result and write JUnit XML and performance JSON to the evidence directory.

| Test ID | Scenario | Environment | Result | Evidence |
| --- | --- | --- | --- | --- |
| T001 | Semantic review claim and uniqueness | PostgreSQL | Passed | Eight independent ingestion sessions, one review, plus migrated partial unique index rejection. |
| T002 | Final quota slot | PostgreSQL | Passed | `test_t014_postgres_last_quota_slot`; one of eight contenders admitted. |
| T003 | Committed revocation while processing | PostgreSQL, Redis, prefork, mocked GitHub | Passed | `test_committed_revocation_before_pre_ai_check`; refreshed disconnected row, no attempt or provider call. |
| T004 | Reservation rollback | PostgreSQL | Passed | `test_reservation_transaction_rolls_back`; SQLSTATE 23505, zero leaked attempts and subsequent slot admission. |
| T005 | Normal queued review | PostgreSQL, Redis, prefork | Passed | PT-002 and signed webhook latency test; real task processing and durable completion. |
| T006 | Worker interruption and restart | PostgreSQL, Redis, prefork, Beat | Passed | `test_prefork_restart_and_beat_recovery`; killed disposable process group and observed recovery after restart. |
| T007 | Broker outage | PostgreSQL, Redis, FastAPI | Passed | PT-001 stopped Redis, observed bounded 503s and durable admission, then verified redelivery. |
| T008 | Duplicate delivery | PostgreSQL, Redis, prefork | Passed | PT-002 sends each logical review twice; one provider call per review. |
| T009 | Stale reservation | PostgreSQL, Redis, prefork, Beat | Passed | Aged lease retained, stale review failed without replay, and the replacement job released its slot under a one-slot cap. |
| T010 | Scheduled recovery | Real Beat and prefork | Passed | Scheduler log and queued review completion after scheduled dispatch. |
| T011 | Legacy migration compatibility | PostgreSQL, Alembic | Passed | `0006 → 0007 → 0008 → 0007 → 0008`, synthetic rows and constraint assertions. |
| T012 | Installation revocation | Local PostgreSQL worker plus mock GitHub API tests | Passed | T003 and SEC-002 deletion/removal tests; hosted App unavailable. |
| T013 | User permission revocation | Mock GitHub HTTP, isolated API | Passed | `test_t005_user_permission_loss_with_active_installation`; hosted grant propagation unavailable. |
| T014 | Clerk token validation | Locally signed JWTs and mocked JWKS | Passed | `test_clerk_auth.py`; hosted Clerk unavailable. |
| T015 | Cross-user data access | Isolated API with mocked identities and grants | Passed | `test_t006_review_id_cannot_bypass_user_scope` and peer scoping regressions. |
| T016 | Webhook acknowledgment | Local FastAPI, PostgreSQL, Redis | Passed | PT-001 and paired ingress-to-completion run. |
| T017 | Queue wait and startup | Local signed webhook and prefork | Passed | Paired ingress, creation and claim timestamps. |
| T018 | Completion by PR size | Local signed webhook and prefork, mocked provider | Passed | Three size bands with 20 paired completions each. |
| T019 | Concurrent review workload | PostgreSQL, Redis, prefork | Passed | PT-002 and eight-way `test_t016_postgres_concurrent_limit`. |
| T020 | Full hosted browser workflow | Hosted sandbox | Blocked | Local signed intake through persistence passed. Hosted sign-in, installation, delivery and browser journey require designated resources. |
| T021 | SEC-003 regression | Synthetic canaries, mock provider and local pipeline | Passed | Existing outbound, persistence, read-time and safe failure assertions. |
| T022 | SEC-004 regression | Offline and real PostgreSQL/Redis | Passed | Existing limits and intake cases plus real contention, duplicate delivery and recovery. |
| T023 | Failure diagnostics | Real worker process log and PostgreSQL | Passed | T003 recorded the review ID and controlled category. Synthetic token and source markers were absent. |
| T024 | Grant immediately before AI transmission | Policy and verification gate | Blocked | T003 covers a commit before the existing pre-AI recheck. The later egress boundary still needs an agreed policy. |
| T025 | Historical provenance integrity | PostgreSQL, Alembic | Passed | Review and finding IDs, immutable SHA, provenance, revocation and receipt links preserved. |

## 11. Functional compatibility

The local source workflow uses the normal review admission, worker and persistence entry points. The changed Celery setting affects result-backend reconnect behavior. It leaves the review state machine, quota rules and result storage contract intact. Existing mocked SEC-002, SEC-003 and SEC-004 coverage includes signed webhook validation, unauthorized repositories, duplicate delivery, exhausted quota, safe terminal failures, cross-user denial, and authorization before report retrieval. Frontend compilation and tests exercise the existing interface independently of live hosted sign-in.

## 12. Identified issues

| ID | Severity | Evidence and affected components | Action and gate |
| --- | --- | --- | --- |
| REQ003-01 | Medium | With local Redis stopped, the original API publish path exceeded the 10 s client deadline. Celery result subscription retries outlived the broker publish retry setting. | Bound result-backend reconnect retries. Keep the real broker stop/start regression. Verify hosted failure timing during staging. |
| REQ003-02 | High | Worker source places the last pre-AI grant check before screening and durable quota admission. This permits a check-to-use interval. The approved egress policy is missing. | Agree on the ordering for concurrent revocation and admission before enabling broader private-code retrieval or controlled release. |
| REQ003-03 | Medium | Hosted authentication, transport, data handling and storage configuration evidence are unavailable. | Verify the approved staging deployment and obtain provider/account evidence before controlled release. |

## 13. Remaining risks and limitations

- The host prefork test is macOS with an explicit fork start method. Deployment parity, actual 270/300 s timeout behavior, natural aging of abandoned reservations, and sustained broker network partitions were not measured.
- Recovery covers committed work and the existing no-replay policy. It does not cover events that never reach persistence, transient processing retry, dead-letter queues or partial-review status. Track those under REQ-007.
- The size fixtures sample three points under one synthetic repository and installation. They do not represent the full mix of provider latency, failure rate, cross-installation load or capacity. Twenty samples per class make the p95 sensitive to individual values.
- Screening covers supported patterns. Hosted AI data governance and the exact grant-to-egress enforcement point remain release gates.

## 14. Requirements verification

| Requirement | Result |
| --- | --- |
| FR-01.1 | GitHub connection and authorization regressions exercised with mock HTTP; hosted installation and redirects blocked. |
| FR-02.4 | Real local acknowledgment measured independently of review processing; hosted latency unavailable. |
| FR-08.3 | Controlled diagnostics and durable abandoned/failure states exercised. Broader operational telemetry remains unverified. |
| NFR-001 | Local authentication, tenant scoping, revocation, signature and safe failure evidence. Hosted TLS/storage and strict egress timing remain open. |
| NFR-003.2 | Pattern screening and request storage flag covered. Provider retention, training settings, residency and agreements unverified. |
| NFR-004 | Local acknowledgment, startup and completion characterized by workload size with mocked external calls. |
| NFR-005 | Real durable uniqueness, quota races and broker/worker recovery tested locally. Broader retries, dead letters and hosted behavior remain open. |
| AC-001 | Synthetic signed webhook burst and PostgreSQL races verify a single durable semantic job and delivery receipts. |
| AC-007 | Existing scoped and revoked-read tests pass with mocked identity providers. Hosted browser path blocked. |

## 15. Final assessment

**Partially Verified.** Real PostgreSQL concurrency, legacy migration, Redis outage behavior, prefork and scheduled recovery, and synthetic local performance passed. The SEC-002, SEC-003 and SEC-004 regression suites passed within their exercised boundaries. Hosted GitHub, Clerk and browser integration, deployed transport/storage and provider settings, and grant freshness at the final transmission boundary remain open.

## 16. Recommended next task

REQ-004 · Repository Context Retrieval at the Reviewed Snapshot. Resolve the grant-to-egress policy and private-code handling gate before expanding the content sent to the provider.
