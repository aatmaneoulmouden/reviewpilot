# Test Report

**Testing scope:** backend results are based on `pytest -v`; frontend results are based independently on `npm test` and `npm run build`. The `pytest -v` restriction applies only to backend testing.

**Backend:** 747 passed, 26 skipped, 0 failed, 1 warning in 50.22 seconds. **Frontend:** 57 passed, 0 failed, 0 skipped; TypeScript/Vite production build passed. Backend counts match the user's terminal result; runtime varies between executions. The 26 backend skips are infrastructure-dependent tests blocked in the default configuration, not passes.

**Conclusion: executed backend and frontend tests passed, and the frontend production build passed.** Infrastructure integration and performance verification remains incomplete under the backend default command. Frontend results and build success are reported separately from the 747 pytest passes.

## Testing environment and tools

Execution date: November 21, 2026 (America/Chicago). The existing VS Code configuration and project installation were reused: Python 3.14.7, pytest 9.1.1, pluggy 1.6.0, anyio plugin 4.15.1, macOS ARM64. The existing backend virtual environment and test-discovery configuration were used, with `backend/` as the test working directory.

Backend libraries include FastAPI 0.142.2, Starlette 1.7.0, httpx 0.28.1, SQLAlchemy 2.0.54, Pydantic 2.13.5 and Celery 5.6.3. Frontend: Node v24.19.0, npm 11.17.0, React 18.3.1, TypeScript 5.6.3 and Vite 5.4.21. Installed versions and actual execution results are recorded directly in this report.

The backend command was:

```sh
# From backend/, using the existing virtual environment:
pytest -v
```

For reproducibility, the actual executable was `.venv/bin/pytest`. `REVIEWPILOT_PERFORMANCE` and `REVIEWPILOT_SECURITY_POSTGRES` were unset to select the default configuration. A separate evidence destination was used during execution to preserve existing project fixtures; it did not change test assertions or selection. Only this report is retained as an added project file. No selection, assertion, or skip condition was modified. No `-m`/`-k` filtering, opt-in infrastructure flags, JUnit option, or additional test invocation was used to produce the backend result.

No Docker services were started or infrastructure workloads enabled for this revised baseline. The test setup isolates application configuration, ignores production environment settings, blocks non-loopback socket connections, and supplies synthetic test configuration. Ordinary integration coverage uses disposable SQLite, real application components and mocked external HTTP/publication boundaries. These are not live-provider end-to-end tests.

## Testing objectives

Testing assessed patch completeness, finding-schema validation, authentication, webhook ingestion, processing and persistence, report authorization, monitoring configuration, failure handling, context-size boundaries, frontend rendering, and production build compatibility. Infrastructure-dependent integration and performance workloads were identified separately when their required opt-in configuration was not enabled.

The application is expected to accept authorized pull-request events, avoid duplicate analysis, preserve immutable review snapshots, reject invalid findings, restrict report access to authorized users, and expose failures without misleading results. Frontend checks assess the display and handling of those states. No new product features were introduced.

## Backend test counts by category

“Collected” includes skipped items; “executed” excludes them. **Blocked is a subset of skipped**, describing why those tests did not execute; the two columns must not be added. The backend category rows partition all 773 collected pytest items. The repository does not exhaustively mark unit versus integration tests, so mixed regression modules remain labeled as mixed instead of inventing a pure split.

| Category | Collected | Executed | Passed | Failed | Skipped | Blocked (within skipped) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Validated backend unit | 12 | 12 | 12 | 0 | 0 | 0 |
| Validated backend integration | 11 | 11 | 11 | 0 | 0 | 0 |
| Additional PostgreSQL integration | 19 | 0 | 0 | 0 | 19 | 19 |
| Real-process integration/recovery | 4 | 0 | 0 | 0 | 4 | 4 |
| Performance workloads | 3 | 0 | 0 | 0 | 3 | 3 |
| Context boundary checks | 4 | 4 | 4 | 0 | 0 | 0 |
| Extended backend regression (mixed unit/integration) | 720 | 720 | 720 | 0 | 0 | 0 |
| **Backend total (`pytest -v`)** | **773** | **747** | **747** | **0** | **26** | **26** |

Backend and frontend together collected 830 items: 804 executed and passed, zero failed, and 26 skipped/blocked. This combined view does not change pytest's own result of 747 passes and 26 skips. Build checks and repeated historical executions are excluded from these totals.

The results above were obtained from actual runner output. The skipped-test distribution and recorded commands are included below; separate generated logs and inventories are not added to the project.

## Backend unit testing results

The dedicated validated unit suite executed **12 parametrized items: 12 passed, 0 failed, 0 skipped**. These cover UT-001 complete/truncated patches and deletion-only locations; UT-002 strict finding/outcome schema, invalid-value rejection, provenance consistency and valid zero findings; and UT-003 the exact authorized-party/signed-email case. The default regression also executed the existing Clerk claim/signature tests and other configuration, schema, provider, security and contract checks.

The 720 mixed regression items include additional unit and integration checks, all passed. Their total is not represented as 720 pure unit tests. Synthetic responses prove the exercised contracts, not the quality of a live model's reasoning.

## Backend integration testing results

The dedicated validated integration suite executed **11 parametrized items: 11 passed, 0 failed, 0 skipped**. These cover IT-001–IT-005 plus the failure-recording-outage supplement:

- Persisted webhook state is visible before dispatch; duplicate/replayed events do not create duplicate analysis.
- The real processor/provider adapter and ORM preserve the review snapshot, findings and provenance; duplicate task delivery does not call the provider twice.
- Injected snapshot, context, provider, output and persistence errors produce controlled failure without misleading partial reports.
- Report access, limits, ordering, historical completion semantics and backend-to-frontend field mapping remain correct.
- Monitoring replacement is atomic, authorized and user-scoped.

These flows use real application layers with mocked external boundaries and disposable SQLite. A passing exception-injection test confirms expected failure handling; it is not a failed test execution. The outage supplement verifies that inability to persist failure can leave a review Running; it does not certify recovery from every database outage.

**23 additional infrastructure integration items were skipped/blocked**: 19 PostgreSQL-only tests and four real-process migration, transaction-rollback, access-revocation and worker-restart tests. PostgreSQL locking, migration execution against legacy PostgreSQL data, Redis delivery, real worker restart and Beat recovery are not verified by this default command. Other API/ORM integrations remain represented within the 720 mixed regression passes.

## Backend performance testing results

The performance directory collected **11 items: 4 executed and passed, 7 skipped/blocked, 0 failed**. Its contents include four functional boundaries, four real-process integration tests and three performance workloads; the directory count must not be interpreted as 11 executed load tests.

| Performance-related coverage | Executed | Passed | Failed | Skipped / blocked | Outcome |
| --- | ---: | ---: | ---: | ---: | --- |
| PT-001 webhook burst | 0 | 0 | 0 | 1 | BLOCKED in default configuration |
| PT-002 worker load | 0 | 0 | 0 | 1 | BLOCKED in default configuration |
| Signed webhook-to-worker latency | 0 | 0 | 0 | 1 | BLOCKED in default configuration |
| Additional real-process integration/recovery | 0 | 0 | 0 | 4 | BLOCKED in default configuration |
| Exact context-size/file-count boundaries | 4 | 4 | 0 | 0 | PASSED functional boundaries |

The four executed boundaries accept eligible 80,000-byte/40-file and 4,000-byte/40-file contexts, and reject 80,001 bytes or 41 files before provider invocation. They do not measure production latency or worker throughput.

`pytest -v` did not enable `REVIEWPILOT_PERFORMANCE=1` or `REVIEWPILOT_SECURITY_POSTGRES=1`. Therefore no burst p95/p99, load throughput, resource-use or recovery-time performance verdict is claimed from this run. The blockers are unmet opt-in prerequisites in this configuration, not proof that Docker or services were physically unavailable. Performance acceptance remains **unverified by this baseline**.

## Frontend testing and build results

Frontend verification uses its existing Node test runner and TypeScript/Vite build independently of the backend `pytest -v` command. Both frontend commands were rerun for this revision from `frontend/`:

```sh
npm test
npm run build
```

| Frontend check | Executed | Passed | Failed | Skipped | Blocked | Actual result |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Unit/component/API-contract tests (`npm test`) | 57 | 57 | 0 | 0 | 0 | Exit 0; runner duration 1,042.91375 ms |
| TypeScript checking and production build (`npm run build`) | Separate build check | Successful | 0 | 0 | 0 | Exit 0; 1,658 modules transformed; Vite 6.13s |

The build is a separate successful verification check, not an additional passed test case. `npm test` executes the established `node --test tests/*.test.mjs` script. `npm run build` executes `tsc -b && vite build`.

During the recorded frontend run, IT-004 rendered the synthetic API response generated by the backend `pytest -v` baseline. A temporary test-only evidence-path adjustment selected that response without modifying assertions; it was reverted after verification. No test-source changes are retained with this report. Coverage includes inbox status distinctions and escaping, API field mapping, repository state, GitHub callback handling, monitoring policy, history, governance and notification settings. These tests do not constitute a real-browser end-to-end or accessibility audit.

Recorded frontend output: `tests 57`, `pass 57`, `fail 0`, `skipped 0`, `duration_ms 1042.91375`. Recorded build output: `1658 modules transformed` and `built in 6.13s`. Both commands exited 0.

## Backend and frontend summaries

| Component / check | Command | Actual result |
| --- | --- | --- |
| Backend | `pytest -v` | **747 passed, 26 skipped, 0 failed, 1 warning in 50.22s**, exit 0 |
| Frontend tests | `npm test` | **57 passed, 0 failed, 0 skipped, 0 blocked**, exit 0 |
| Frontend build | `npm run build` | **TypeScript and Vite passed**, exit 0; 1,658 modules; Vite 6.13s |

Only backend results use `pytest -v`. Frontend test results and build verification come from the frontend's own commands. The backend baseline was retained from its actual recorded execution; it was not rerun for this documentation clarification.

## Failed tests, root causes, fixes and regression

**No test failed in the backend `pytest -v` baseline or the current frontend `npm test` run.** The current frontend build also succeeded. No application fix was required by these results, and no assertion or security control was relaxed to obtain them.

The single warning is an existing `StarletteDeprecationWarning`: Starlette's TestClient use of httpx is deprecated. It is a dependency migration notice, not a failed assertion. No dependency change was made solely to hide it.

A temporary test-evidence path adjustment was used to render the newly generated backend response in frontend IT-004; all assertions were retained and the frontend suite passed. That adjustment and the temporary log-ignore exception were reverted. No application or test-source changes are included with this report.

A separate earlier opt-in execution observed a repeated PT-001 latency failure: p95 1.030 seconds and 1.015 seconds against a 1-second threshold. Database pool waits and admission-lock contention were the leading diagnosis, without definitive query-level attribution. This is outside the requested backend `pytest -v` baseline, so it is not counted as a default-run failure or treated as fixed. The skipped PT-001 test cannot establish that the earlier issue disappeared.

## Requirements coverage

The table defines each tested requirement directly. Passing conclusions apply to the local fixture scope described here; they do not establish complete live-service acceptance.

| Case | Requirement | Actual coverage in the default run | Verdict |
| --- | --- | --- | --- |
| UT-001 | Retrieve complete patch context and preserve valid changed-code locations | Complete/truncated patch, count mismatch and deletion-only locations | PASSED |
| UT-002 | Validate structured findings and consistent review provenance | Strict current outcome contract and provenance; invalid variants rejected | PASSED in current contract scope |
| UT-003 | Authenticate trusted identities and reject invalid tokens | Authorized-party/signed-email and Clerk claim/signature regressions | PASSED with mocked identity-provider boundary |
| IT-001 | Authenticate webhook events, prevent duplicate reviews and persist work before dispatch | Signed ingestion, deduplication, committed dispatch and functional recovery | PASSED with mocked publication boundary |
| IT-002 | Analyze the pinned commit once and atomically persist verified results | Real processor/provider adapter, persistence and duplicate-task handling | PASSED with synthetic external responses |
| IT-003 | Handle processing errors without publishing partial or misleading reports | Controlled error handling without misleading reports | PASSED; failure-recording outage limitation retained |
| IT-004 | Restrict reports to authorized users and display review status accurately | Scope, ordering, limits, legacy semantics and regenerated API-to-React mapping | PASSED |
| IT-005 | Replace monitoring selections atomically within the authorized user scope | Atomic authorized monitoring replacement and user isolation | PASSED |
| PT-001 | Acknowledge concurrent webhook bursts promptly without duplicate review records | Full burst test skipped; no latency/throughput measurement | BLOCKED / SKIPPED |
| PT-002 | Process queued reviews within proposed load budgets while enforcing context limits | Full worker load skipped; four exact boundaries passed | BLOCKED overall; boundaries PASSED |

**Defined-case total: 8 passed, 0 failed, 2 blocked cases out of 10.** These case-level totals differ from the 773 parametrized pytest items. Blocked full workloads are not promoted to passes because related functional checks passed.

## Skipped tests and remaining limitations

All 26 skipped items require explicit disposable-infrastructure opt-in. Their distribution is:

| Test area | Skipped items | Required prerequisite |
| --- | ---: | --- |
| Webhook-burst and worker-load tests | 2 | `REVIEWPILOT_PERFORMANCE=1` plus verified disposable PostgreSQL/Redis |
| Real-process migration, rollback, revocation, restart and latency tests | 5 | `REVIEWPILOT_PERFORMANCE=1` plus verified disposable PostgreSQL/Redis |
| Governance and retention integration tests | 3 | `REVIEWPILOT_SECURITY_POSTGRES=1` plus disposable local PostgreSQL; Redis where required |
| Manual-retry admission races | 4 | `REVIEWPILOT_SECURITY_POSTGRES=1` plus disposable local PostgreSQL; Redis where required |
| Monitoring-policy integration tests | 3 | `REVIEWPILOT_SECURITY_POSTGRES=1` plus disposable local PostgreSQL; Redis where required |
| Notification concurrency and broker-recovery tests | 2 | `REVIEWPILOT_SECURITY_POSTGRES=1` plus disposable local PostgreSQL; Redis where required |
| Review-history migration and concurrency tests | 2 | `REVIEWPILOT_SECURITY_POSTGRES=1` plus disposable local PostgreSQL; Redis where required |
| Quota, concurrency and duplicate-admission security tests | 5 | `REVIEWPILOT_SECURITY_POSTGRES=1` plus disposable local PostgreSQL; Redis where required |

These skips limit claims about real database races, migration behavior, quotas under contention, worker lifecycle, broker failures and full performance. Opt-in tests were not enabled merely to change the requested `pytest -v` outcome.

Other unverified acceptance areas include live GitHub/Clerk authorization flows, actual OpenAI quality and billed cost, real email receipt, approved isolated execution of reviewed-repository validation tools, hosted deployment behavior, representative semantic retrieval quality, independent human adjudication, and browser/accessibility testing. Expected unavailable/fail-closed and fake-provider test outcomes do not establish those capabilities. Those acceptance workflows are not additional collected tests and are excluded from numerical totals.

The 747 default pytest passes demonstrate the behavior asserted by the executed tests. They do not establish that all project requirements are satisfied, that full performance acceptance passed, or that the application is ready for release. The earlier opt-in performance failure summarized in this report remains unresolved.

## Overall testing conclusion

The **backend `pytest -v` baseline passed with skips: 747 passed, 26 skipped, 0 failed and 1 warning**. Independently, **frontend `npm test` passed all 57 tests and `npm run build` passed TypeScript checking and production bundling**. Functional cases UT-001–UT-003 and IT-001–IT-005 passed in their local fixture scope; PT-001 and full PT-002 remain blocked/skipped in this baseline. No new product features or Step 4 work were performed.
