# ReviewPilot test cases

## Unit cases

### UT-001 — Validate complete unified patches

- **Requirement reference:** project_requirements.pdf, section 4, requirement 3 (Context retrieval), page 2; section 9, finding-location acceptance criterion, page 11.
- **Objective:** Accept complete hunks and reject truncated/inconsistent patches without external requests.
- **Preconditions:** Import `patch_lines`; no DB, network or worker. Use patch `@@ -1 +1 @@\n-x = 1\n+x = 1 / divisor`, with one addition and one deletion.
- **Steps:** (1) Call with additions=1, deletions=1. (2) Repeat with a two-line hunk header but only the one-line replacement. (3) Repeat the valid patch with additions=2. (4) Supply a complete deletion-only patch `@@ -1 +0,0 @@\n-x = 1`, additions=0, deletions=1.
- **Expected results:** First returns `{1}`; second and third raise `ReviewProcessingError` with code `context`; deletion-only returns an empty new-side location set.
- **Pass/fail criteria:** All four exact outcomes must match; acceptance of incomplete patches or invented deleted-file locations fails.

### UT-002 — Strict finding and outcome contract

- **Requirement reference:** project_requirements.pdf, section 4, requirement 4 (AI review), page 2; section 6, Output, page 4; section 9, finding-schema acceptance criterion, page 11.
- **Objective:** Validate the implemented machine-readable schema and provenance consistency.
- **Preconditions:** A valid JSON `ProcessingOutcome` with commit SHA S1 (`"a"` repeated 40 times), nonblank summary, one High finding on `app.py:1–1`, confidence 0.9, and valid version-1 OpenAI provenance with finding_count=1.
- **Steps:** (1) Parse with `ProcessingOutcome.model_validate_json`. (2) Independently change severity to Critical, confidence to 1.01, end_line below start_line, summary to whitespace, path to `../app.py`, or add an unknown field. (3) Independently change provenance SHA or finding_count. (4) Parse a valid empty findings list with finding_count=0.
- **Expected results:** Original and consistent empty result accepted; each invalid variant raises validation error.
- **Pass/fail criteria:** Every invalid variant rejected; zero findings accepted only with matching provenance.

### UT-003 — Reject invalid Clerk JWT claims

- **Requirement reference:** project_requirements.pdf, section 5, Security, page 3; section 9, repository-authorization acceptance criterion, page 11.
- **Objective:** Enforce JWT trust and origin claims before protected data access.
- **Preconditions:** Test RSA key and matching mocked JWKS; configured exact issuer and authorized party `https://test.example`; no audience configured. Valid RS256 token has sub, sid, exp in future, matching azp and signed verified-email claims.
- **Steps:** (1) Verify valid token. (2) Independently submit expired exp, wrong issuer, wrong azp, missing sid, pending sts, and tampered signature. Track Clerk profile requests.
- **Expected results:** Valid token returns trusted identity. Each variant raises `InvalidToken` or its `ExpiredToken` subtype; none reaches profile lookup.
- **Pass/fail criteria:** All invalid tokens rejected with zero profile requests; valid token accepted.

## Integration cases

### IT-001 — Signed webhook ingestion, deduplication and dispatch recovery

- **Requirement reference:** project_requirements.pdf, section 4, requirements 2 (Event ingestion) and 7 (Review lifecycle), page 2; section 5, Security and Scalability and resilience, page 3; section 9, event-ingestion acceptance criteria, page 11.
- **Objective:** Exercise HTTP ingestion, persisted snapshots and post-commit dispatch as one flow.
- **Preconditions:** FastAPI client, disposable DB, active monitoring for repository 10, fake webhook secret; define S1 as `"a"` repeated 40 times and S2 as `"c"` repeated 40 times; queue spy opens an independent DB session. No Clerk token. Sign exact body bytes with HMAC-SHA256 and include event/delivery headers.
- **Steps:** (1) POST opened/S1 as delivery d1; inspect durable row inside queue spy. (2) Repeat d1, then use d2 with same PR/S1. (3) POST synchronize/S2 as d3, then replay d1. (4) Independently test invalid signature, signed unsupported action, and signed unmonitored repository. (5) In a fresh fixture make queue dispatch fail for d1, then restore dispatch and redeliver d1.
- **Expected results:** First 202 accepted with persisted Queued/S1 and d1 before publish; duplicates return 202 ignored/duplicate with same ID. S2 creates a second review; replay leaves PR head S2. Invalid signature gives 401/no write; unsupported action and unmonitored repository give 202 ignored/no write. Failed publish gives sanitized 503 while retaining Queued; redelivery republishes the existing row. Queued duplicates may publish additional tasks.
- **Pass/fail criteria:** Exactly one webhook review per PR/SHA; no head rollback or unauthorized writes; publish always follows commit; recovery creates no extra row. Duplicate task delivery is permitted, duplicate processing is not.

### IT-002 — Real processor completion and duplicate worker delivery

- **Requirement reference:** project_requirements.pdf, section 4, requirements 3 (Context retrieval), 4 (AI review) and 6 (Reporting), page 2; section 5, Prompt-injection defense and Scalability and resilience, page 3; section 9, commit-identity and finding-schema acceptance criteria, page 11.
- **Objective:** Require validated analysis before atomic completion.
- **Preconditions:** Define S1 as `"a"` repeated 40 times, S2 as `"c"` repeated 40 times, and B as `"b"` repeated 40 times. Queued/S1 row in a disposable database, active subscription bound to same user's Connected installation; mutable local PR head deliberately S2. Real task/processor/provider; HTTP fixtures return metadata head S1 before and after comparison, B…S1 diff changing `app.py` with patch `@@ -1 +1 @@\n-x = 1\n+x = 1 / divisor` (one addition and one deletion), and completed OpenAI response `resp_test`. Separate observer session and request counters.
- **Steps:** (1) Run task with one valid finding and observe Running/started_at during provider request. (2) Inspect persisted summary, finding, commit, provenance and Completed timestamp from fresh session. (3) Deliver task again. (4) Repeat with fresh row and genuinely structured zero-findings response. Inspect provider request in both runs.
- **Expected results:** Exactly one provider call per review; analysis targets S1 despite local head S2. Completion includes report and matching SHA/count/context-hash provenance. Empty findings is verified completion with a summary. Request contains configured model, strict JSON schema, separate trusted instructions/untrusted input, `store=false`, no tools, and max_output_tokens=6000.
- **Pass/fail criteria:** All persistence and request assertions match; no completion from placeholder return and no second provider call.

### IT-003 — Failed processing never publishes a misleading report

- **Requirement reference:** project_requirements.pdf, section 4, requirement 8 (Failure handling), page 2; section 5, Prompt-injection defense, page 3; section 9, failure-reporting acceptance criterion, page 11.
- **Objective:** Reject stale/unsupported/invalid analysis and roll back result writes.
- **Preconditions:** Fresh IT-002 fixture per variant; controllable HTTP responses and one-shot DB flush failure. DB remains available to persist failure afterward.
- **Steps:** Independently inject (1) changed head on final PR recheck; (2) missing patch; (3) provider 429; (4) finding on a line absent from the diff; (5) flush failure during result persistence. Capture task exception and read report through authenticated `GET /api/reviews` as subscriber. Inspect result tables and counters.
- **Expected results:** Codes respectively `snapshot`, `context`, `provider`, `output`, `persistence`; Failed and completed_at set, no summary/findings/provenance. First two make no AI request; remaining HTTP scenarios make one with no retry. Exceptions/API messages use controlled `ERRORS` text, without injected credential/payload markers; API returns analysis_verified=false, summary=null, findings=[].
- **Pass/fail criteria:** Every variant fails safely and saves no partial report. DB outage preventing failure persistence must be reported separately as potentially stranded Running, not treated as successful failure recording.

### IT-004 — Report isolation and historical completion semantics

- **Requirement reference:** project_requirements.pdf, section 4, requirement 6 (Reporting), page 2; section 5, Security, page 3; section 9, repository-authorization acceptance criterion, page 11.
- **Objective:** Restrict report access and distinguish verified empty analysis from legacy completion.
- **Preconditions:** Users A/B; active A subscription to R1, inactive A subscription to R2, B-only subscription to R3. Seed verified Completed reports with/without findings, legacy Completed without provenance, and Failed with unsafe stored error text. Auth fixture supplies trusted identities; ORM/inbox route remain real.
- **Steps:** (1) GET `/api/reviews` unauthenticated. (2) GET as A with limit=2, then default limit. (3) GET as B; request limits 0 and 101. (4) Render returned rows through actual `ReviewInbox` with frontend field-name mapping.
- **Expected results:** Unauthenticated 401; only actively subscribed repository rows visible. Limit=2 returns newest two ordered by created_at then id descending; default caps at 100; invalid limits 422. Legacy remains Completed in storage but API withholds summary/findings and UI labels “Analysis unverified / unavailable.” Verified empty report says analysis completed with no findings. Failed exposes only controlled error. Queued/Running never imply no findings.
- **Pass/fail criteria:** No cross-subscription leakage, exact ordering/limit/status semantics, no unsafe error or legacy-content exposure.

### IT-005 — Authorized monitoring replacement is atomic and user-scoped

- **Requirement reference:** project_requirements.pdf, section 4, requirement 1 (Repository administration), page 2; section 5, Security, page 3; section 9, repository-authorization acceptance criterion, page 11.
- **Objective:** Save only accessible repository IDs and preserve selections on rejected replacements.
- **Preconditions:** A/B with Connected installations and existing selections; real monitoring handlers/ORM, mocked GitHub installation/list APIs. Accessible repositories 10 and 20; inaccessible ID 30; fake metadata from GitHub only.
- **Steps:** (1) PUT `/api/repositories/monitored` as A with IDs [10,20,20], then GET. (2) Attempt replacement [10,30]. (3) GET as both users. (4) PUT [] as A and GET again. (5) Repeat PUT with no authentication and, separately, disconnected connection.
- **Expected results:** Valid selection returns 200 with exactly IDs 10/20 and one subscription per user/repository, bound to A's connection. Inaccessible replacement returns 403 and preserves prior selections. B remains unaffected. Empty list clears A's selection. Missing auth returns 401; disconnected connection 409.
- **Pass/fail criteria:** Exact replacement/deduplication, atomic denial and user isolation; no metadata trusted from client.

## Performance cases

### PT-001 — Webhook burst acknowledgement and duplicate contention

- **Requirement reference:** project_requirements.pdf, section 4, requirement 2 (Event ingestion), page 2; section 5, Performance and Scalability and resilience, page 3; section 9, one-job-per-delivery acceptance criterion, page 11.
- **Objective:** Measure acknowledgement independently of analysis under concurrent duplicate traffic.
- **Preconditions:** Disposable PostgreSQL/Redis, migrated schema, API with recorded process/pool configuration; active monitored repository, fixed signed small payloads. Workers paused to isolate ingestion. Proposed workload: 500 requests, 20 concurrent clients, 100 distinct PR/SHA pairs with five deliveries per pair (include exact replay and new delivery IDs). Proposed warm-path budget: p95 acknowledgement ≤1 second, p99 ≤3 seconds, zero unexpected errors.
- **Steps:** (1) Warm API/DB/broker for 30 seconds without timing setup. (2) Submit randomized burst, measuring send-to-full-response duration, codes, accepted/duplicate counts, DB lock wait and API CPU/RSS. (3) Inspect committed jobs and queue messages. (4) Repeat three times with clean data. (5) Separately repeat a small burst with broker unavailable and measure sanitized 503 responses/durable rows; report this outage separately from normal latency.
- **Expected results:** Healthy requests return 202 with no inline GitHub/AI processing, exactly 100 review rows, no duplicates despite races. Multiple queue messages per review are allowed. Broker outage retains durable Queued rows and exposes safe failure; three-second socket settings are per-operation limits, not an end-to-end response guarantee.
- **Pass/fail criteria:** Functional fail for lost/duplicate review rows, head corruption, external analysis in request or unexpected healthy-path errors. Provisional performance pass requires all three repetitions within proposed percentile budgets; requirement-level timing verdict remains Pending until SLO approval. Report throughput and lock contention, including failure diagnostics.

### PT-002 — Worker throughput and review-size boundaries

- **Requirement reference:** project_requirements.pdf, section 4, requirement 3 (Context retrieval), page 2; section 5, Performance and Scalability and resilience, page 3.
- **Objective:** Measure queue-to-start/completion by size while verifying bounded context and duplicate claims.
- **Preconditions:** Disposable PostgreSQL/Redis, real worker at concurrency=4, 100 fresh jobs: 50 small (1 file, ≤5,000 serialized UTF-8 bytes), 50 large (40 complete files, 79,000–80,000 bytes). Valid synthetic GitHub fixture responses satisfy changed-file counts and full SHA checks; local provider fixture waits 0.5 seconds and returns valid 0- or 30-finding outputs. Deliver each task twice. Record t_enqueue, DB started_at/completed_at and external call counts; clocks synchronized. Proposed budgets: all 100 jobs complete ≤120 seconds after enqueue; p95 Running-to-Completed ≤5 seconds in each size class. Queue-to-start is measured and reported, with its target still unspecified.
- **Steps:** (1) Warm connections; run workload three times with clean data and collect throughput, queue wait, processing percentiles, worker CPU/RSS and DB pool waits. (2) Separately submit complete contexts at exactly 80,000 and 80,001 UTF-8 bytes, and 40 versus 41 files. Control JSON serialization overhead, not just raw patch size. (3) Check provider calls, status and provenance after all deliveries.
- **Expected results:** Each valid job is analyzed once and persists coherent Completed data; duplicate deliveries cannot claim Running/terminal rows. Context of exactly 80,000 bytes/40 files is eligible if every other constraint holds. 80,001 bytes or 41 files fails `context` before provider call. Larger jobs may take longer; metrics expose that difference. Configured provider timeout defaults to 60 seconds but is not a review completion SLA or hard total-duration bound.
- **Pass/fail criteria:** Functional fail for duplicate provider processing, partial completion, accepted over-limit context or provider calls on rejected jobs. Provisional timing pass requires proposed completion/processing budgets in all repetitions; approved product-level performance verdict remains Pending. Memory has no specified acceptance budget: report peak RSS rather than inventing a pass threshold.
