# ReviewPilot — Stage 3 peer demonstration brief

## Project and requirements

ReviewPilot is an AI-assisted GitHub pull request review application for MIS-7623. React/Vite and Clerk provide the workspace; FastAPI/PostgreSQL store authorized repository subscriptions and reports; signed GitHub App webhooks enqueue immutable PR commits through Redis/Celery; the worker retrieves the changed-file diff and validates structured AI output.

Main implemented requirements, retaining [Stage 1 traceability](test_cases.md):

| Requirement | Functionality and demonstration |
| --- | --- |
| §4 R1 Repository administration | Authorized GitHub connection, accessible repository listing and user-scoped monitored selections |
| §4 R2 Event ingestion | Signed opened/synchronize/reopened webhooks, deduplication, durable Queued record before dispatch |
| §4 R3 Context retrieval | Full immutable SHA, complete changed-file patches; bounded context of 40 files/80,000 serialized UTF-8 bytes |
| §4 R4 AI review | Structured summary and High/Medium/Low findings with validated changed-file locations |
| §4 R6 Reporting | Authenticated inbox with persisted findings and verified analysis; legacy completion shown as unverified |
| §4 R7 Review lifecycle | Queued → Running → Completed, or Failed; duplicate workers cannot claim a terminal/in-progress job |
| §4 R8 Failure handling / §5 Security | Controlled errors, authorization, input validation and rollback of partial reports |

Scope is changed-file diff analysis. RAG, automated test/lint execution, email notifications, GitHub comment publication and automatic retries/recovery are not implemented. Database model placeholders do not establish those capabilities. Schema/location validation does not prove semantic correctness of AI advice.

## Testing strategy and actual outcomes

Use three distinct evidence layers: unit contracts; integration through real routes/ORM/processor with isolated SQLite and mocked external transports; supplementary interactive testing of the deployed UI. Browser testing cannot replace automated tests or a service-backed performance workload.

**Stage 2: 10 validated cases — 8 PASS, 0 FAIL, 2 BLOCKED.** Backend regression: **319 passed, 0 failed, 2 blocked skips**. Frontend: **28 passed**; production build successful. These are historical October 13, 2026 results verified against existing logs/XML, not a new Stage 3 execution. See [test report](test_report.md) and [evidence manifest](evidence/manifest.json).

Unit examples:

- UT-001: valid complete hunks accepted; truncation/count mismatch rejected; deletion-only context has no invented new-side location. PASS.
- UT-002: strict finding/provenance schema rejects invalid severity/confidence/path/line ranges and inconsistent SHA/count; consistent zero-findings outcome accepted. PASS.
- UT-003: expired, wrong issuer/party, missing session, pending and tampered Clerk claims rejected before profile lookup. PASS.

Integration examples (all PASS):

- IT-001: HMAC webhook ingestion, persisted snapshot before queue publication, duplicate suppression and dispatch recovery.
- IT-002: real processor/worker with synthetic GitHub/provider transport; independent observer sees Running, then coherent report/provenance; duplicate makes no second provider call.
- IT-003: stale snapshot, unavailable patch, provider error, invalid finding and persistence failure roll back reports and expose controlled errors.
- IT-004: active subscriber isolation, latest-100 limit/order and frontend rendering of real synthetic API rows; legacy completion differs from verified empty analysis.
- IT-005: atomic monitoring replacement verifies accessible IDs, deduplicates and preserves other users' selections.

Performance plan:

- PT-001: 500 requests, 20 clients, 100 PR/SHA pairs, three repetitions and separate broker-outage run. Provisional p95 ≤1 s/p99 ≤3 s.
- PT-002: three repetitions of 100 jobs, 50 small/50 large, concurrency 4 and duplicate deliveries. Provisional all-job completion ≤120 s and processing p95 ≤5 s per size class.
- Both full workloads are **BLOCKED** because dedicated PostgreSQL/Redis resources were unavailable. Docker will not be started for this assignment. Timing targets await approval as product SLOs; no full-load latency/throughput claim exists.
- Isolated PT-002 byte/file boundaries passed, but do not make PT-002 pass or measure deployment performance.

## Supplementary browser results

**Browser checks: 13 PASS, 0 FAIL, 6 BLOCKED (19 total).** Actual authenticated navigation, healthy connection refresh, local monitoring selection/restoration, existing test-review details, sign-out, protected UI redirects and desktop/mobile views were exercised. New connection setup, monitoring server save, live Queued/Running transitions, independent GitHub/DB comparison, forced empty/error recovery and signed-out API response are blocked. Read the current [browser test report](browser_test_report.md) for exact executed steps, verdict counts, evidence and limitations. Demonstrate only states actually observed; if a workflow is blocked, say so and use clearly labeled automated evidence to explain its contract. Never present fixtures, source behavior or AI observations as live results or student-team feedback.

## Problems and corrective actions

Stage 2 found an incorrect test timestamp fixture (corrected and retested), stale empty-monitoring README wording (corrected), and unavailable performance resources (still blocked). No application source defect was confirmed by executed automated coverage. Worker/database outages may strand Running rows; commit/publication crashes may strand Queued rows. Automatic recovery and outbox remain absent.

Stage 3 browser observations and recommendations are recorded separately in the browser report. No peer-driven source improvements have begun. The repository-root README still describes an empty scaffold despite implemented application code; recommend refreshing it in a separately scoped documentation change. Deployment health must be demonstrated, not inferred from source.

## Demonstration script (about 7–10 minutes)

1. **Introduce (1 min):** explain the problem, stack, diff-only scope, authorized test repository `aatmaneoulmouden/reviewpilot-test`, and confidentiality precautions.
2. **Authentication (1 min):** show sign-in and the signed-out redirect; presenter enters credentials privately. Show authenticated navigation only if available.
3. **Connection/monitoring (1–2 min):** show actual connection status and Repositories. Point out saved versus unsaved selection and the authorized repository. Avoid changing unrelated subscriptions or installation permissions.
4. **Review inbox (2 min):** use existing safe test PR rows. Expand a real row to explain its immutable commit, actual status and any visible summary/severity/file location. Explain unverified completion and failure messages where actually visible. Do not create/update PRs or trigger AI to stage an example.
5. **Testing evidence (2 min):** open the validated cases and Stage 2 report; explain one unit and one integration example, the 8/0/2 verdict and 319/28 framework counts. Show genuine browser evidence and distinguish blocked full performance workloads.
6. **Peer discussion (2 min):** ask questions below, record the reviewing team's actual answers in [peer feedback](peer_feedback.md), then provide those answers to begin Phase F.

If live sign-in or integrations are unavailable, show the accessible UI and report that limitation explicitly. Do not manufacture a complete review lifecycle or findings. Do not show passwords, OTPs, tokens, personal contact details or callback codes on the projector.

## Questions for the reviewing team

1. Are these test cases sufficient for the main requirements? Which requirement has the weakest evidence?
2. What edge cases should we add for authentication, monitoring, webhook duplicates or stale PR commits?
3. Are connection errors and recovery instructions understandable and actionable?
4. Can you distinguish Queued, Running, Failed, verified completion and historical unverified completion?
5. Are finding severity, commit identity, file/line location and suggested actions clear enough to judge usefulness?
6. Is the difference between passing boundary checks and blocked full performance workloads clear? What measurements should follow?
7. Does the desktop/mobile experience reveal confusing navigation or missing accessibility support?
8. How could the demonstration, traceability and evidence report be improved?

## Remaining limitations / handoff

A genuine project-team review is still required. The feedback template is intentionally pending. Phase F begins only after the user supplies actual feedback; assess suggestions critically, implement scoped accepted changes and rerun affected tests. No deployment, commit, push, PR changes, costly review trigger or Docker start is authorized by this demonstration brief.
