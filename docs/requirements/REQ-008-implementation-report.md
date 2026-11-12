# REQ-008 — Review Versions, Searchable History, and Human Dispositions

## 1. Executive summary

ReviewPilot groups execution attempts by immutable PR snapshot and shows which snapshot is current. The dashboard can search and page through authorized review history, open a particular attempt, inspect other versions of that PR, record a human decision, and download the selected report as JSON. Existing AI findings, validation evidence and attempt outcomes are preserved.

## 2. Original requirements and gaps

The original requirements, architecture, REQ-001 gap analysis/traceability/backlog, REQ-004A through REQ-007, and SEC-002 through SEC-005 informed the implementation. No repository or parent `AGENTS.md` was present. Before this change, the inbox showed recent attempts; paid deduplication used PR/head, with no explicit snapshot grouping, history search, export or human decision record.

| Requirement | Implementation |
| --- | --- |
| FR-07, AC-003 | Snapshot grouping, durable current selection, historical outcomes and retry lineage |
| AC-007 | Clerk and current GitHub repository grants on history, reports, decisions and export |
| AC-008, NFR-006 | Advisory AI findings and separate, auditable human dispositions; exact evidence matching only |
| NFR-007 | Search, version and attempt navigation, labeled controls and actionable conflict feedback |
| NFR-008 | Actor, timestamp, action, previous and new disposition, and replay identity; existing recovery records preserved |

## 3. Review versioning

A logical PR is the existing `pull_requests` row keyed by the immutable GitHub repository identity and PR number. Installations scope intake, authorization and quota ownership; reinstalling an App does not redefine the GitHub PR. A version is unique on `(pull_request_id, head_sha, base_sha)` and has an immutable creation timestamp and UUID tie breaker. Prompt, model configuration and review mode remain attempt provenance; they were not webhook deduplication dimensions. A base change at the same head is a distinct reviewed snapshot.

Intake, reconciliation and manual admission use the existing repository row lock before assigning versions. One partial unique index permits at most one current version per PR. The signed PR update timestamp rejects stale webhook observations. A tie between distinct snapshots, or an observation that cannot be safely ordered after a live check, requires a live snapshot comparison under the admission lock. Webhook verification mints a short-lived App token limited to that repository and PR read permission. Reconciliation revalidates prospective changes using an existing live user grant. A verified force-push back to a known snapshot selects that version without replaying an attempt. Delivery replay cannot move the pointer.

The worker may attach a previously unpinned legacy attempt when GitHub supplies its base, but it cannot select the current version. Processing status remains independent of current or superseded state. Unknown legacy associations and unresolved legacy current status are labeled unclassified.

## 4. Review attempts

`reviews.id` remains the execution identity and `retry_of_review_id` remains the direct predecessor. Same-snapshot retries share a version. REQ-004A can still target a newer live snapshot from a failed attempt: the child is assigned to the newer version while retaining its predecessor link. Live verification under the admission lock, rather than successful retry execution, can update current selection. REQ-007 stage retries remain on their original attempt. Existing delivery, queue, quota and paid invocation ledgers are retained.

## 5. Stable finding identity

The existing finding UUID is always the per-attempt identity. For new diff-only output, the worker can derive a private anchor from GitHub's file blob SHA, change type and complete, screened file patch. The report derives a logical fingerprint from the logical PR, anchor, category, path, line range and exact screened title, explanation and evidence. A finding can match across versions only when all those inputs are unchanged. In the absence of an eligible anchor, exact evidence can link findings within the same snapshot. Missing, redacted or duplicate evidence fingerprints are unclassified; a moved line, renamed file or changed text is not inferred to be the same issue. A match does not merge finding rows or transfer human decisions.

## 6. Human dispositions

| State | Allowed actions |
| --- | --- |
| Open | Acknowledge, dismiss, escalate |
| Acknowledged | Dismiss, escalate |
| Escalated | Dismiss, resolve |
| Dismissed or resolved | Reopen |

Dismissal and resolution are final until explicitly reopened. Dismiss, escalate and resolve require plain-text explanations of up to 1,000 characters with at least eight letters or numbers. Acknowledge and reopen allow an optional explanation. The API rejects disallowed control characters, redacts detected secrets before saving, and derives the actor from the authenticated local user. The same current repository grant is required for all actions, including decisions on historical findings. Decisions never change severity, AI confidence, code references, validation or processing status.

## 7. Append-only decision history

The latest event is the source of current state; there is no second mutable disposition field to drift from history. PostgreSQL locks the finding row and the transaction checks the expected revision, validates the transition and inserts the event. A failed insert leaves no state change. A repeated request UUID with the same actor and payload reuses the committed state; reuse with a different payload or a conflicting expected revision returns 409. PostgreSQL rejects updates, deletes and truncation through a statement trigger. Privileged administrators can alter database controls; this is not a tamper-proof external audit log.

## 8. Search and pagination

History accepts repository UUID, PR number, processing status, current/superseded/unclassified version state, finding severity and approved finding category, and an inclusive creation lower bound / exclusive upper bound. Search accepts up to 100 characters and matches live authorized repository names, an exact PR number (with optional `#`), or a 7–40 character hexadecimal head prefix. Legacy titles are screened for display and excluded from the search index. Finding filters use an indexed existence query instead of loading finding contents.

History uses descending `(created_at, id)` keyset pagination, up to 100 attempts per page; the dashboard uses 20. An insertion ahead of the cursor does not shift older pages. This is a live query, so filters, authorization or historical data changes may affect later pages. There is no unscoped count. The PR version endpoint pages through attempt metadata (up to 50) so large retry histories are bounded, and the dashboard groups loaded attempts by snapshot creation time and UUID.

## 9. Export

JSON export is tied to the requested attempt and its snapshot. It includes an explicit allowlist of repository/PR and version metadata, processing outcome, verified summary, finding evidence and impact, confidence, pinned links, validation status, human dispositions and decision history. It omits raw tool diagnostics, provider credentials, recovery details and unscreened source. The report uses the same screening and provenance checks as the dashboard. Maximums are 250 decision events and 512,000 UTF-8 bytes; overflow returns 413. Responses use a server-generated UUID filename, `application/json`, `nosniff` and `private, no-store`. CSV is outside scope.

## 10. Database changes

Alembic `0013` adds `review_versions`, review version links, PR ordering metadata, a private finding anchor, and `finding_decisions`. Snapshot and current uniqueness, same-PR version FK, same-review finding FK, actor FK, decision revision and request uniqueness, disposition checks, and the append-only trigger protect integrity. Indexes cover PR/version attempts, global and status history, and category/severity lookup. The webhook dedup index adds pinned base while retaining delivery uniqueness.

Backfill groups only records with a stored pin or matching head/base provenance; no SHA is synthesized. It selects a legacy current snapshot only when the stored PR head identifies one unambiguous version. Unknown rows retain their original attempt IDs, retry relationships, timestamps, statuses, findings and validation data.

## 11. API changes

All paths below are relative to `/api/reviews` and require Clerk plus current GitHub authorization:

| Method and path | Response |
| --- | --- |
| `GET /` | Existing `{reviews}` contract by default; `view=history` or a history filter returns metadata, `next_cursor`, and authorized repository options |
| `GET /{review_id}` | Selected report with version metadata and each verified finding's disposition, revision and matching scope |
| `GET /{review_id}/versions` | Paginated attempts for the same authorized PR, with each attempt's version and retry parent |
| `GET /{review_id}/findings/{finding_id}/history` | Current disposition and revision, 25 newest events, optional `before` continuation |
| `POST /{review_id}/findings/{finding_id}/disposition` | Accepts `action`, `expected_revision`, `request_id` and optional `rationale`; returns the saved/current decision |
| `GET /{review_id}/export` | Screened JSON attachment for exactly this attempt |

Unauthenticated requests use the existing authentication errors. Missing and inaccessible resources return a scoped 404, conflicts return 409, malformed requests return a sanitized 422, and oversized decision bodies and exports return 413. Existing retry response and path remain intact.

## 12. Frontend changes

The Reviews page loads metadata in pages and opens one report at a time. Filters persist while exploring a report. Related attempts are grouped by version; reviewers can open earlier reports and download the selected JSON. Findings retain the AI report and validation display. Decision controls show permitted transitions, required explanations, pending and outcome states, and paginated history with reviewer and time. On conflict the form reloads the current disposition and keeps the explanation.

## 13. Security

SEC-002 remains the authority: every new read or write scopes queries to currently verified repository grants. SEC-003 screening covers reports and reviewer explanations, while the export omits raw diagnostics and uses explicit fields. React renders explanations as text. SEC-004 signing, bounded intake, durable queue claims and paid invocation deduplication remain in force. The only new GitHub operation is read verification of a snapshot; there are no PR writes or notification actions.

## 14. Compatibility

REQ-004A retry lineage and eligibility remain; duplicate webhooks and reconciliation still share admission. REQ-005 evidence, impact and links and REQ-006 validation status and tool evidence remain separate. REQ-007 retains Partial outcomes, automatic stage recovery and reconciliation. Legacy completed reports without verified provenance still show their metadata without claiming confirmed findings.

## 15. Automated tests

| Verification | Passed | Failed | Skipped | Blocked | Not run |
| --- | ---: | ---: | ---: | ---: | ---: |
| Backend functional and PostgreSQL tests | 661 | 0 | 0 | 0 | 0 |
| Backend service and workload tests | 7 | 0 | 0 | 0 | 0 |
| Frontend Node tests | 47 | 0 | 0 | 0 | 0 |
| Headless Chrome smoke test | 1 | 0 | 0 | 0 | 0 |

The final combined backend run passed all 668 tests in 387.87 seconds. It ran with both PostgreSQL and service performance tests enabled. PostgreSQL verified the migration, database trigger and concurrent writes. Redis, Celery and PostgreSQL ran in disposable local services for the service tests. GitHub, Clerk and OpenAI were mocked. The frontend production build passed. The Chrome smoke test used a synthetic API and exercised history, pagination, older-version selection, dismissal, focus after saving, decision history and export.

The first service run exposed outdated test assumptions about admission capacity and immediate broker recovery. The two affected workloads now size the test-only admission caps for their sample sizes. The outage test verifies that attempts persist and waits for their saved retry times before redelivery. The signed-webhook latency and Redis recovery tests passed on rerun with the original latency thresholds. Production configuration was outside the test scope.

Live GitHub and Clerk verification, production rollout, and a full screen-reader assessment were not run. The final backend log and JUnit results are in `/tmp/reviewpilot-req008-resume/`. The Chrome smoke test evidence is in `/tmp/reviewpilot-req008-evidence/`. The frontend build and Node test logs are `/tmp/reviewpilot-req008-build.log` and `/tmp/reviewpilot-req008-frontend.log`.

| Test IDs | Evidence |
| --- | --- |
| T001–T010 | Version/base change, timestamp ties, force-push and delayed events, retry grouping, concurrent admission, worker completion and legacy lineage |
| T011–T014 | Exact evidence within a snapshot, cross-version unchanged diff anchor, PR isolation, ambiguous matches and no disposition carry-forward |
| T015–T024 | Scoped filters, input validation, metadata-only pages, insertion-stable keyset navigation and unauthorized/empty results |
| T025–T036 | State transitions, actor identity, event replay, failed-insert atomicity, PostgreSQL concurrency, revocation and evidence preservation |
| T037–T041, T043 | Selected snapshot, live access, secret redaction, output caps and diagnostic exclusion |
| T042 | Not applicable: no CSV endpoint |
| T044–T054 | Frontend rendering and interaction tests with mocked API responses: search, page controls, attempt selection, decisions, conflicts, export and escaped rationale |
| T055–T063 | Existing security, manual retry, finding contract, validation, recovery and signed webhook suites; historical PostgreSQL migration and append-only trigger |

## 16. Performance

A synthetic TestClient sample used 205 SQLite attempt rows, one verified report and finding, a page size of 20 and 10 sequential requests per operation with mocked GitHub grants. Median request times were 10.83 ms for history, 11.33 ms for version history, 6.37 ms for a disposition write and 6.08 ms for export. In the local PostgreSQL and Redis webhook test, three runs of 500 deliveries each had p95 latencies of 0.350, 0.329 and 0.334 seconds. Each run created 100 attempts. These figures describe the isolated test environment.

## 17. Limitations

Search is intentionally limited to approved metadata. Finding identity does not infer moved lines, renamed files or equivalence across changed evidence; even a valid match does not transfer a disposition. Live verification adds a bounded GitHub request path on ambiguous ordering. Live Clerk/GitHub authorization and production behavior were not exercised. A full screen-reader assessment remains unverified.

## 18. Acceptance criteria

| Criteria | Result and evidence |
| --- | --- |
| Logical PR grouping, distinct versions, retries within a snapshot, current/superseded state and traceable historical attempts | Passed. See T001–T010 and T063 |
| Duplicate/out-of-order admissions and obsolete worker completion | Passed. See T005–T009 |
| Stable identities where reliable; uncertain findings and decisions stay separate | Passed. See T011–T014 |
| Authorized search, repository/PR/status/version filters, pagination | Passed. See T015–T024 |
| Acknowledge, dismiss with rationale, escalate and final disposition | Passed. See T025–T029 |
| Append-only events, actor, timestamps, safe concurrency and replay | Passed. See T030–T035 and T063 |
| Authorized, selected historical export and sanitization | Passed. See T036–T041 and T043 |
| Frontend navigation, filters, decisions and export | Passed. See T044–T054 |
| Historical data, Partial, validation evidence, retries and webhook compatibility | Passed. See T055–T063 |
| Regression tests executed, implementation report present, REQ-009 out of scope | Passed. See test totals and scope in this report |
| Production rollout, live GitHub/Clerk, and screen-reader acceptance | Not Verified |

## 19. Modified files

- Database and models — `backend/alembic/versions/0013_review_history.py` and `backend/app/models/{__init__,repository,review}.py`.
- Admission and processing — `backend/app/github/service.py`, `backend/app/webhooks/{schemas,service}.py`, and `backend/app/reviews/{queue,reconciliation,results,retry,service,tasks,versions}.py`.
- History, decisions and export — `backend/app/reviews/{history,routes}.py`.
- Dashboard — `frontend/src/{App.tsx,ReviewInbox.tsx,ReviewHistory.tsx,styles.css}`.
- Tests — `backend/tests/{test_models,test_review_history,test_review_processing}.py`, `backend/tests/performance/{test_performance,test_req003}.py`, and `frontend/tests/review-history.test.mjs`.

## 20. Deployment considerations

Apply migration `0013` before deploying coordinated API and worker versions, then the dashboard. Test the backfill and lock duration with staging data, verify live GitHub access and App PR-read permission, and exercise a controlled webhook, historical export and decision. No additional configuration or production changes were made. The downgrade deletes version links and decision history and cannot restore the earlier webhook uniqueness index when multiple bases were admitted for one head. Back up the data and plan a forward fix before attempting any rollback on a populated system.

## 21. Next requirement

REQ-009 — Configure Branch and Language Monitoring Policies. It was not started.
