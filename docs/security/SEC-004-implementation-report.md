# SEC-004 — Webhook Security and AI Cost Protection

Date: 2026-11-10. Finding: SEC-F003 (Medium). Final status: **Partially Resolved — implementation complete; production-dialect concurrency and real worker crash verification blocked by unavailable disposable infrastructure.**

## 1. Executive summary

Webhook intake now rejects oversized declared bodies before reading and bounds incremental body retention. Exact-byte HMAC authentication remains mandatory. Durable delivery references and the existing semantic uniqueness index prevent repeat review creation; leased publication limits redundant queue sends. Installation-scoped PostgreSQL reservations cap paid attempts and concurrent calls at the worker's screened HTTP boundary. One immutable attempt per review prevents paid replay, including after ambiguous timeouts. Recovery republishes stranded queued work and fails abandoned running jobs without replaying paid requests.

No production services, migrations, deployment, commits, pushes or PRs were performed. Frontend behavior and existing four review statuses remain unchanged. The original finding's broader concerns about aggregate request rates, monitoring pagination and global budgets remain residual risks outside this requested implementation.

## 2. Root cause and initial evidence

Initial findings were recorded before implementation in `docs/security/SEC-004-design-notes.md`. No applicable `AGENTS.md` was present in the repository or checked parent paths.

- `backend/app/webhooks/routes.py`: `body = await request.body()` buffered all bytes before authentication, without a Content-Length or actual-byte cap. HMAC used SHA-256 and constant-time comparison before JSON parsing.
- `backend/app/webhooks/service.py`: repository row locking and `duplicate_review()` already reused PR/head reviews, but only the initial delivery ID was retained. Any duplicate returning a Queued review caused another `.delay()` in routes.
- `backend/app/models/review.py` and migration `0005`: unique `github_delivery_id` plus partial unique `(pull_request_id, commit_sha)` for nonnull delivery IDs already protected webhook semantic creation. PR uniqueness scopes numbers to repository UUIDs backed by immutable GitHub IDs. Historical manual duplicates are allowed and must survive.
- `backend/app/reviews/tasks.py`: conditional Queued -> Running UPDATE was already concurrency safe, but a worker crash could strand Running rows; publish failures needed a future GitHub redelivery. Failed and Completed task deliveries were no-ops.
- `backend/app/reviews/service.py`: live installation/user/repository checks before retrieval, before AI and before persistence were already present. `backend/app/reviews/provider.py` was the sole HTTP AI boundary and already screened both input and output, capped context/output, requested `store=false`, and used no automatic HTTP retries.
- No usage/quota service or token-cost ledger existed. Redis in `backend/app/celery_app.py` was broker/result storage, not an accounting authority. No manual review/retry HTTP mechanism exists. Review statuses are Queued, Running, Completed and Failed.

The design therefore extends existing database claims instead of replacing the queue, provider, authorization or secret scanner.

## 3. Architecture and security design

```mermaid
flowchart TD
    A[GitHub webhook] --> B[Validate size headers]
    B --> C[Stream raw bytes up to configured cap]
    B -->|Oversize| X[413 without reading body]
    C -->|Exceeded| X
    C --> D[Exact raw-byte HMAC verification]
    D -->|Invalid or missing| Y[401]
    D --> E[Validate supported event and schema]
    E --> L[Installation changes: durable idempotency and revocation]
    E --> F[Lock repository; check local authorized monitoring and installation]
    F --> G[Reuse semantic review; persist delivery reference]
    G --> H[Commit Queued review and installation owner]
    H --> I[Acquire dispatch lease; publish Celery task]
    I --> J[Conditional Queued to Running claim]
    J --> K[Live SEC-002 grant; bounded GitHub context retrieval]
    K --> M[Recheck same grant; SEC-003 input screening]
    M --> N[Lock installation; check quota and active leases]
    N -->|Denied| Z[Failed with controlled quota/concurrency code]
    N --> O[Commit unique paid-attempt reservation]
    O --> P[One OpenAI HTTP attempt]
    P --> Q[Release concurrency slot; retain usage]
    Q --> R[SEC-003 output validation and sanitization]
    R --> S[Live same-grant check; atomic results and Completed]
    P -->|Failure/timeout| T[Failed; attempt remains charged]
    U[Celery Beat every 60 seconds] --> V[Bounded recovery task]
    V -->|Expired publication lease| I
    V -->|Running older than 900 seconds| W[Failed abandoned; never paid replay]
```

### Intake and authentication

`read_webhook_body()` uses `Request.stream()`. A single ASCII numeric Content-Length above the limit returns 413 before the receive callable is invoked. Negative, malformed, combined or duplicate lengths and simultaneous Content-Length/Transfer-Encoding return 400. Absent or understated lengths cannot bypass actual streamed-byte counting. A chunk crossing the limit is rejected before appending it; reading stops immediately. The retained bytearray never exceeds the configured limit; converting to bytes temporarily adds another bounded copy. A single ASGI chunk is allocated upstream and is outside this application's retention guarantee.

Exactly-at-limit bodies remain eligible for the existing HMAC verification. Supported PR actions remain opened/synchronize/reopened. Existing installation deletion/suspension/unsuspension and repository addition/removal processing remains supported. Errors never log raw body data. Unexpected webhook persistence errors now return a generic 503 with suppressed underlying traceback context, avoiding SQL parameter exposure.

No other application middleware buffers bodies, and no additional ASGI body cap is configured in this repository. Reverse proxies/server transport buffering and slow clients require deployment-level body limits, timeouts and rate controls; they were not inspected or changed.

### Delivery identity and semantic deduplication

The durable identity remains `(immutable repository identity, PR number, head SHA)`, represented by existing PR/review foreign keys and the existing partial unique index. A repository row lock serializes normal webhook updates; uniqueness is the final PostgreSQL guard. Distinct commits, PRs and repositories remain independent. Completed/Failed/Running reviews never reset on duplicate events. Lookup prioritizes exact delivery mappings, then original delivery IDs, then the oldest existing semantic review deterministically.

New `webhook_review_deliveries` rows retain **every accepted PR delivery**, including semantic duplicates, in the same transaction as review creation or reuse. A changed replay of a previously accepted delivery cannot move the PR head or create another review. Installation lifecycle delivery idempotency continues using its existing table. Ignored events have no review side effects and need no paid reservation.

Authorized installations share the same canonical repository/PR/head result. Installation switching never creates an automatic reanalysis of identical code. The model/prompt configuration does not version this canonical identity: configuration updates intentionally do not trigger paid regeneration. Historical manual rows with null delivery IDs remain untouched; no new uniqueness rule is imposed on historical duplicates. The oldest historical equivalent can be reused. No automatic or public manual rerun feature is added.

### Ownership and authorization

New webhook reviews bind `quota_installation_id` to a connected, credential-bearing, active monitored installation. When GitHub supplies installation metadata, intake matches that installation; known removed repositories and deleted-installation tombstones are excluded. Legacy signed payloads lacking installation metadata use a deterministic connected monitored installation for compatibility. Shared users consume the same installation budget. Historical/manual rows with no owner bind to the first live authorized grant at the paid boundary.

Execution remains subject to SEC-002 live installation and user-repository verification before retrieval, before AI and before result persistence. A bound review never falls back to another installation to obtain quota. Pending work with revoked access fails without a reservation or HTTP AI call. Quota ownership does not confer repository access. External access can still change during any network request; post-call authorization protects result persistence, but cannot undo a request already sent.

### Atomic quotas and paid-attempt lifecycle

The authoritative state is PostgreSQL, shared across API/worker processes. Redis is unchanged. Each installation has a lazily inserted `ai_quota_owners` serialization row. `INSERT ON CONFLICT DO NOTHING` handles first-owner races; a no-op UPDATE takes its write lock. Under that lock the worker checks the review's Running status, unique attempt identity, paid usage in the current window and active execution leases, then inserts the attempt and binds any legacy owner. All checks and the insert commit in one short transaction. No lock is held for the external AI call. Unsupported database dialects fail closed; SQLite is supported for offline transaction tests.

Windows are UTC Unix-epoch-aligned fixed intervals, using database wall time taken after acquiring the owner lock (avoiding transaction-start timestamps predating lock waits). Defaults allow 100 attempts per 86400 seconds and two active paid calls per installation. Usage is an indexed count of immutable attempt records, not a per-process counter. Window changes require consistent configuration on all workers; changing duration repartitions existing timestamps. Boundary bursts can consume a full budget on either side of a fixed window.

The provider requires an explicit `before_send` callback. Its SEC-003 screening finishes before invoking the callback and before opening the HTTP operation. The worker callback durably reserves the attempt. A fresh request, queued record or accepted webhook is not a charge. Screening/retrieval/auth failures before admission consume no attempt. Immediately admitted requests count conservatively even if a later local transport error prevents sending. HTTP failures, timeouts, output rejection and unknown outcomes retain usage; an API timeout never implies free work. No provider token or monetary estimates are fabricated.

The attempt primary key is the review ID: **at most one paid attempt per review for its lifetime**, even after a fixed-window rollover, process restart or manual status reset. Failed reviews are terminal; repeated same-head webhook deliveries cannot retry them. New commits remain eligible subject to authorization and quota. Quota/concurrency denials become Failed with safe `quota`/`concurrency` error codes; there is no automatic deferral or new frontend status.

The service releases the concurrency slot in `finally` only if **that invocation** successfully reserved it; a duplicate denial cannot release another worker's slot. It never refunds the usage record. If release storage fails, the worker fails safely and the lease still expires. Database errors before admission prevent HTTP sends; errors after an ambiguous reservation may conservatively consume usage without a send.

### Queue and crash recovery

`publish_review()` atomically leases a Queued row for 60 seconds before `.delay()`. Immediate duplicate webhooks do not republish it. On a known publish error, the lease clears for retry and the durable row remains. If the publisher dies before send, or broker acknowledgment is lost, an expired lease allows safe at-least-once publication. Duplicate tasks cannot claim an already Running/Completed/Failed review. Final completion also requires a conditional Running -> Completed transition in the result transaction; results roll back if the running claim is no longer valid.

Celery Beat schedules `recover_reviews` every 60 seconds. Each pass selects at most 100 stale running and 100 queued rows. Queued leases eligible for retry are republished. Running jobs older than 900 seconds become Failed/abandoned and are never re-executed automatically. Normal calls release slots; abandoned paid leases expire after 600 seconds and stop counting toward concurrency without refunding usage.

Review tasks have a 270-second soft and 300-second hard limit. Slot expiration safety assumes Linux **prefork workers enforcing that hard limit**: an old task must be dead before its lease stops counting. These timeouts are code-configured, but real hard-kill recovery was not exercised locally. Other pools or direct long-lived processor invocation invalidate that timing assumption. The provider may continue remote processing after client death; concurrent quota limits local paid requests, not OpenAI's internal processing lifetime.

### Operational visibility and SEC-003

Metadata-only logs record oversized intake, invalid signatures, delivery/semantic duplicates, invocation reservations, quota/concurrency denials, completed/failed reviews and stale-running recovery. Logs use controlled outcome names and review/installation IDs; raw headers, deliveries, PR descriptions, diffs, credentials, SQL parameters and provider bodies are omitted. SEC-003 input/output screening and task-level output screening remain active. New errors use controlled messages and never fall back to unscreened data.

## 4. Configuration

All settings use existing environment/dotenv conventions, with process environment precedence. They are not secrets. Accepted values are integers in `[1, 2147483647]`; zero does not disable protection. Invalid values fail closed. Deploy the same quota settings to all workers.

| Variable | Purpose | Default | Operational implications |
| --- | --- | --- | --- |
| `GITHUB_WEBHOOK_MAX_BODY_BYTES` | Raw webhook retention cap | `1048576` (1 MiB) | Larger legitimate metadata/list payloads require an explicit increase; bounds scale with concurrent requests. |
| `AI_REVIEW_QUOTA_LIMIT` | Attempt count per installation/window | `100` | Counts admitted ambiguous/failed sends, not webhook count. |
| `AI_REVIEW_QUOTA_WINDOW_SECONDS` | Epoch-aligned fixed-window duration | `86400` | Default UTC daily window; changing it repartitions usage. |
| `AI_REVIEW_MAX_CONCURRENT` | Active paid-call leases per installation | `2` | Denials are terminal Failed reviews, not waiting jobs. |

The 1 MiB default fits the application's metadata-only intake and separate 80 KB diff-context boundary; no production payload distribution was available. It intentionally rejects some payloads below [GitHub's documented 25 MB cap](https://docs.github.com/en/webhooks/webhook-events-and-payloads#payload-cap), checked 2026-11-10. Review legitimate 413 events before increasing it. Existing OpenAI model, output caps and bounded timeout settings are unchanged.

Operational constants: 60-second publication lease/recovery schedule, 100-row recovery batches, 600-second paid lease, 900-second stale-running threshold, 270/300-second soft/hard task limits. These are not additional environment variables.

## 5. Database changes and deployment order

Alembic revision `0008_ai_review_protection.py` follows `0007`:

- Nullable `reviews.quota_installation_id` (bigint), preserving historical rows.
- Nullable `reviews.dispatch_after` (UTC timestamp), queue publication eligibility.
- `ai_quota_owners`: installation bigint primary key and lock field with default zero. No-op updates serialize admission; it is not a usage counter.
- `ai_review_attempts`: review UUID primary/FK, installation FK, attempted/expiry/released timestamps. Composite owner/time and owner/lease indexes support usage/concurrency queries. There is no automatic history deletion.
- `webhook_review_deliveries`: delivery primary key and indexed review FK; backfilled from existing unique nonnull review delivery IDs.

Existing semantic indexes/constraints are retained. Historical duplicates are not deleted, rewritten or subjected to a failing broader unique constraint. Upgrade and downgrade PostgreSQL SQL generation is tested offline. Downgrade drops the new protection ledger/tables/columns and therefore loses quota history; never run mixed old/new workers during rollback. No online PostgreSQL migration was run here.

Deployment sequence: pause intake, drain/stop old workers, apply migration in the authorized environment, configure every updated process consistently, start prefork workers and one separate Celery Beat scheduler, then enable updated intake. Existing queued rows have null leases and can be recovered. Old paid history cannot be backfilled from unknown costs; the ledger begins at rollout. Drain old Running jobs because they have no new attempt reservation. Verify staging PostgreSQL races and hard-kill recovery before treating deployment guarantees as validated.

Scheduler command from `backend/`: `.venv/bin/celery -A app.celery_app:celery_app beat --loglevel=INFO`. Workers retain the existing task entry point; use the prefork pool. Redis receives no new durability requirement; PostgreSQL queued rows recover broker loss while quota attempts survive in PostgreSQL.

## 6. Modified files

| Files | Purpose |
| --- | --- |
| `backend/app/config.py`, `backend/.env.example` | Validated protection settings and defaults. |
| `backend/app/webhooks/routes.py` | Streamed size checks, preserved HMAC, safe storage errors, leased dispatch. |
| `backend/app/webhooks/schemas.py`, `backend/app/webhooks/service.py` | Installation binding, persistent accepted deliveries, deterministic reuse and local revocation exclusions. |
| `backend/app/models/review.py`, `backend/app/models/usage.py`, `backend/app/models/__init__.py` | Dispatch/owner fields and durable quota/delivery models. |
| `backend/alembic/versions/0008_ai_review_protection.py` | Nondestructive upgrade/backfill and downgrade. |
| `backend/app/reviews/quotas.py` | Atomic owner lock, fixed-window attempt accounting and concurrency release. |
| `backend/app/reviews/provider.py`, `backend/app/reviews/service.py` | Required screened invocation callback, same-owner authorization, slot release. |
| `backend/app/reviews/results.py`, `backend/app/reviews/tasks.py`, `backend/app/celery_app.py` | Controlled errors, task limits, conditional completion, bounded recovery and Beat schedule. |
| `backend/tests/test_sec004.py` | New intake/lifecycle/quota/transaction/security regressions and optional PostgreSQL races. |
| `backend/tests/test_github_webhooks.py`, `backend/tests/test_models.py` | Extra dispatch commit, safe storage response and expanded migration expectations. |
| `backend/tests/test_review_processing.py`, `backend/tests/test_sec002.py`, `backend/tests/test_sec003.py`, `backend/tests/test_stage2_integration.py`, `backend/tests/performance/bootstrap.py` | Forward the required invocation callback in HTTP test wrappers; explicit no-op callbacks only in isolated provider-screening tests; account for added transaction boundaries. |
| `backend/tests/conftest.py` | Remove inherited AI quota environment settings from test configuration. |
| `backend/README.md`, `docs/security/SEC-004-design-notes.md`, this report | Operations, initial analysis, design and verification evidence. |

## 7. Regression tests

Tests use pytest, actual SQLAlchemy transactions on temporary SQLite databases, signed TestClient intake, and mocked GitHub/OpenAI HTTP. New threaded races exercise real writes; they are not substitutes for PostgreSQL isolation testing. Optional PostgreSQL tests use a random isolated schema at the fixed existing disposable localhost:55432 database, never inherited production URLs.

| Test ID | Scenario | Status | Notes |
| --- | --- | --- | --- |
| SEC-004-T001 | Valid signed webhook | Passed | Existing webhook persistence and new boundary test. |
| SEC-004-T002 | Oversized declared length | Passed | Receive callable never invoked. |
| SEC-004-T003 | Missing/misleading length, oversized stream | Passed | Third synthetic chunk never read. |
| SEC-004-T004 | Exact boundary | Passed | Valid signature processed at exact maximum. |
| SEC-004-T005 | Missing/invalid signature | Passed | Existing matrix plus bounded body test. |
| SEC-004-T006 | Duplicate delivery | Passed | No repeat publication; durable mapping and changed-payload replay. |
| SEC-004-T007 | Distinct deliveries, same head | Passed | One review and immediate queue send. |
| SEC-004-T008 | New commit | Passed | Distinct review allowed. |
| SEC-004-T009 | Separate repositories | Passed | Also covers separate PR numbers. |
| SEC-004-T010 | Completed review | Passed | Reused without requeue/payment. |
| SEC-004-T011 | Failed retry | Passed | Forced status reset still cannot replay an existing attempt. |
| SEC-004-T012 | Within quota | Passed | Durable ledger plus full successful HTTP pipeline. |
| SEC-004-T013 | Exhausted quota | Passed | Terminal safe Failed status and no new HTTP call. |
| SEC-004-T014 | Simultaneous final quota slot | Blocked | Eight-thread real SQLite transaction race passes; PostgreSQL race skipped for missing disposable service. |
| SEC-004-T015 | Concurrent semantic duplicates | Blocked | PostgreSQL ingestion/reservation race implemented, skipped; existing index and concurrent SQLite worker claim verified. |
| SEC-004-T016 | Concurrent paid limit | Blocked | Slot denial/release/expiry pass offline; simultaneous PostgreSQL race skipped. |
| SEC-004-T017 | Worker failure | Passed | Stored lease expiry and stale-running recovery tested; real prefork process kill not run. |
| SEC-004-T018 | Ambiguous OpenAI timeout | Passed | Attempt retained, slot released, forced retry makes no second HTTP call. |
| SEC-004-T019 | Restart persistence | Passed | Fresh engine/session retains attempt identity and quota; deployment process/broker restart not run. |
| SEC-004-T020 | Revoked authorization | Passed | New zero-reservation check plus complete SEC-002 suite. |
| SEC-004-T021 | Secret screening | Passed | Actual mocked outbound body and saved summary; complete SEC-003 suite. |
| SEC-004-T022 | Independent owners | Passed | Different installation budgets remain independent. |
| SEC-004-T023 | Shared installation | Passed | Two live-connected users, first disconnected after usage; second still denied same installation quota. |
| SEC-004-T024 | Committed row, publish failure | Passed | Redelivery and periodic recovery paths; lost-message lease retry also verified. |
| SEC-004-T025 | Safe logs/storage failures | Passed | Oversized payload and injected quota SQL failure never expose canary content; safe Failed status. |

Additional tests cover malformed/conflicting size headers, positive bounded configuration, owner fallback denial, fixed-window rollover, denied-duplicate slot protection and eight-thread worker claim exclusion.

Final backend command from `backend/`: `.venv/bin/python -m pytest -q -ra --tb=short` completed with **433 passed, 0 failed, 5 skipped** (49 new SEC-004 tests passed, three new PostgreSQL cases skipped; two pre-existing real PostgreSQL/Redis performance workloads skipped). All webhook/signature, persistence, task, GitHub integration, SEC-002 and SEC-003 cases passed. After the final database-wall-time refinement, focused SEC-004, processing and migration/model tests also passed: **84 passed, 3 skipped**. One existing Starlette/HTTPX TestClient deprecation warning remains. `git diff --check` passed. Offline upgrade/downgrade SQL tests passed as part of the suite.

The local Docker CLI is present, but an approved read-only daemon check reported it could not connect to the Docker daemon. No listener was found on the existing disposable PostgreSQL test port, and no local PostgreSQL binaries were available in the checked paths. No services were installed or production endpoints substituted. The three PostgreSQL race cases are intentionally opt-in, not silently replaced with mocks. Run `REVIEWPILOT_SECURITY_POSTGRES=1 .venv/bin/python -m pytest -q tests/test_sec004.py -k postgres` after provisioning the existing disposable infrastructure. Frontend tests were not run because no frontend code changed.

## 8. Performance and cost considerations

Duplicate identities reuse stored reviews; a unique attempt row and conditional worker claim prevent repeat paid invocation. Immediate duplicate events avoid repeat queue publication. Recovery deliberately uses at-least-once publication after lease expiry, so a prolonged queue backlog can still accumulate harmless duplicate task messages; paid execution remains bounded.

Quota admission adds a short installation-row write lock, indexed usage/concurrency counts and one insert/commit. Slot release adds a short update/commit. All shared users serialize only at admission for the same installation; independent owners have separate rows. Attempt rows remain stored indefinitely and counts grow with usage; indexes limit the relevant ranges but no measured performance improvement is claimed. There is no new remote coordination service.

An accepted webhook is not a paid request. Worker death after reservation conservatively consumes one attempt, possibly without a send; slots recover by expiry. A remote request can remain billable after a local timeout. Fixed-window bursts, per-call token variability and authorized installation proliferation remain cost exposure. Count quotas and the existing 6000 output-token cap bound request frequency, not exact dollars. There is no global monetary or cross-installation budget.

## 9. Limitations and residual risks

- **Unverified PostgreSQL runtime atomicity:** design uses PostgreSQL unique indexes/upsert/write locks, but actual concurrent PostgreSQL transactions were not executed. Online migration and real multi-process Celery/Redis restart/kill behavior remain unverified.
- **Worker timing dependency:** concurrency leases assume 300-second hard task termination under prefork. Disabling limits, unsupported pools or direct processor use can let work outlive a lease. Remote OpenAI work may outlive client termination regardless.
- **Scheduler dependency:** without Beat (or explicit recovery execution), queued publish failures depend on redelivery and stale Running statuses are not reconciled. Slot expiration is checked during admission even without Beat. Recovery batches cap work per pass, so large backlogs take multiple passes.
- **Infrastructure outages:** PostgreSQL failures stop new paid work and may strand status/release writes until recovery; Redis outages stop publication/recovery task transport. Accounting is never disabled. Raw infrastructure log collectors must also avoid recording request/SQL parameters outside these controlled application boundaries.
- **Intake/resource DoS:** byte limits bound each retained body, not simultaneous connections, server/proxy buffers, ASGI chunk allocation, slow uploads, database growth or request frequency. Valid many-head events can still consume GitHub calls and queued rows before quota denial. Global admission budgets, route throttling and monitoring-pagination caps from the broader original assessment are not part of this request.
- **Fairness and account scope:** per-installation quota cannot cap aggregate spend across many installations; an actor controlling several authorized installations has several budgets. Legacy ownerless rows choose a live grant; new webhook rows have sticky owners. All processes must use consistent settings and migrations.
- **History and retries:** no old cost ledger can be inferred; historical data and unknown old paid attempts remain as-is. There is deliberately no automatic same-commit retry, including screening, transient provider and concurrency failures. This limits availability in exchange for bounded paid attempts; new commits remain eligible. Administrative creation of unrelated manual rows is a trusted database capability, not a public route.
- **Egress and source protection:** SEC-002 external authorization can change mid-request, and SEC-003 remains pattern-based with its existing documented limitations. No new consent, global cost analytics, secret scanner or billing system is introduced.

## 10. Acceptance criteria

| Criterion | Verification |
| --- | --- |
| Configurable bounded streamed intake, early declared rejection, exact boundary | Verified offline with receive-call and signed HTTP tests. |
| Mandatory exact-byte HMAC and existing event behavior | Verified by webhook/signature and integration suites. |
| Durable identical-delivery and semantic reuse; new commits/PRs/repos independent | Verified offline; migration SQL and existing indexes inspected. |
| Duplicate Completed/Failed rows do not reset/retry | Verified with task/webhook and forced-reset attempt tests. |
| Quotas use stable shared-installation identity with no user switching bypass | Verified with ledger and actual two-user worker test. |
| Atomic quotas/deduplication across PostgreSQL processes | **Incomplete runtime verification**; three PostgreSQL tests blocked. |
| Concurrent-call bounds and slot release/expiration | Offline denial/release/expiry verified; real PostgreSQL race and prefork kill verification incomplete. |
| Reservation state survives connection recreation; ambiguous failures charged | Verified with fresh engine, timeout and forced replay tests. |
| Quota denial does not stay Queued/Running; failed jobs have bounded paid attempts | Verified terminal Failed and one-attempt-per-review behavior. |
| Dispatch failure/lost message has durable recovery path | Verified direct/eager task logic with real transactions and mocked publication; real broker outage not run. |
| SEC-002 authorization and SEC-003 screening remain active | Verified existing complete suites and new outbound/persistence tests. |
| Security-safe operational logs | Verified controlled code paths and captured canary tests; external infrastructure log settings not inspected. |
| Migration preserves historical reviews and generates reverse SQL | Verified offline upgrade/downgrade SQL tests; online migration not run. |
| Existing normal workflow functional; no frontend changes | Verified full offline backend suite. |
| Comprehensive regression tests and explicit blocked coverage | Implemented all T001–T025 scenarios with limitations above. |
| No unrelated features, deployment, production migrations or automatic Git publication | Verified final change scope and performed operations. |

SEC-F003 must not be marked fully resolved until the blocked PostgreSQL races, staging migration and prefork crash recovery checks pass in disposable infrastructure. The broader SEC-001 assessment's global-budget/rate/monitoring concerns remain explicitly outside the narrower requested remediation.

## 11. Recommended next step

After infrastructure verification, request a focused security regression assessment covering SEC-F001, SEC-F002 and SEC-F003 together, including authorization changes during execution, secret screening at every provider boundary, bounded intake, parallel PostgreSQL admission, broker failures and real worker hard termination. This separate assessment was not executed as an additional initiative.

Suggested Conventional Commit: `fix(security): enforce webhook limits and ai review quotas`. No commit was made.
