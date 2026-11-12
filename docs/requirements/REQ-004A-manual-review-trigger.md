# REQ-004A — Manual review trigger

## 1. Overview

An authorized reviewer can request another AI review after a failed attempt. The retry uses the current GitHub pull request snapshot and the existing Celery worker. The failed attempt and its diagnostics remain in history.

## 2. User workflow

In **Reviews**, expand a failed review and select **Retry Review**. The inbox refreshes after the request and continues polling every 15 seconds. Open **View retry attempt** to see progress or findings. The new attempt is labeled **Manual retry** and links back to the previous attempt when both are in the inbox. If the retry fails, expand that failed attempt to request another.

## 3. Eligibility

The source review must be `Failed`. A queued, running, or completed source cannot be retried. The caller must have an active monitoring selection on a live, connected GitHub App installation with access to the repository. Archived or disabled repositories are excluded. GitHub must report the PR as open and unmerged. Another queued, running, or completed review for the current PR/head prevents a new attempt. Replays of a previously accepted source return its existing child after live repository authorization.

## 4. API

`POST /api/reviews/{review_id}/retry` takes a server-assigned review UUID in the path and a Clerk bearer token. No request body or idempotency key is required. The API resolves the repository, installation and snapshot itself. A new attempt returns `202 Accepted`:

```json
{
  "review_id": "f56b0001-77e0-427c-89b2-c385891d0562",
  "retry_of_review_id": "f56b0002-77e0-427c-89b2-c385891d0562",
  "status": "Queued",
  "trigger_source": "manual_retry"
}
```

Replay returns `200 OK` with the existing child and its current status (`Queued`, `Running`, `Completed`, or `Failed`). The existing JSON `detail` string carries errors: `401` for invalid or absent authentication; `404` for missing or inaccessible review, revoked access, or unavailable PR; `409` for an ineligible review, active or completed current snapshot, or closed/merged PR; `429` for an exhausted installation budget or concurrency limit; `503` for GitHub, storage, or dispatch outages. A dispatch error can occur after the retry has been saved. Responses exclude GitHub credentials, source material, and raw provider diagnostics.

## 5. Attempt lifecycle

A retry adds a `reviews` row with its own ID, timestamps, pinned head and base, initiating connection, quota installation, and a link to its immediate failed predecessor. The predecessor is never reset or modified. The inbox exposes the link and classifies rows as `manual_retry`, `webhook`, or `legacy` when no source is recorded.

## 6. GitHub verification

Admission verifies the App installation and the caller's user-to-repository grant, then uses that user's GitHub App token to fetch bounded PR metadata. It checks the PR number, base repository ID, open state, merged flag, and both full commit SHAs in the same response. The worker verifies both SHAs before retrieval and confirms the PR still matches after comparing them. A moved base or head, or a PR closed before diff retrieval completes, fails safely. The worker does not substitute the new PR state or use the mutable local head.

## 7. Concurrency and idempotency

The failed review ID is the replay key. A unique parent constraint allows one direct child, regardless of request headers or whether the child has finished. A user can start a new attempt from that child only after it fails. Admission uses the same PostgreSQL repository row lock as webhook ingestion and checks for active or completed work on the resolved PR/head while holding it. Webhook semantic deduplication already searches all reviews for the PR/head, so it recognizes a manually created row. A new row is committed before the existing leased publisher sends its ID. Replays, duplicate webhooks, and broker redelivery cannot claim the same work twice. On publication error, the existing dispatcher makes the durable row eligible for Celery Beat recovery or a later replay.

## 8. Quota enforcement

Retry admission checks the same installation budget and active limit under the SEC-004 quota owner lock. It accounts for pending manual attempts that have yet to reach the paid boundary. These checks do not create a billable reservation. The worker checks capacity again and writes one durable paid attempt per review immediately before potential provider egress. A webhook can consume available capacity before a queued retry reaches that boundary, in which case the worker records a controlled failure. A paid or ambiguous call on the original review keeps its ledger entry. There is no separate per-user quota in the existing system.

## 9. Security

SEC-002 checks the caller's connection and live repository access before exposing eligibility or staging a retry. The worker is bound to the initiating connection and installation; another user's access cannot replace a revoked grant. It rechecks before retrieval, at AI egress and before persisting the report. SEC-003 screening, untrusted input handling, output validation and safe dashboard rendering use the existing pipeline. SEC-004 still controls webhook intake, database claims, paid attempts and slot release. Repository-aware mode continues to use configured context limits and pinned objects.

## 10. Frontend

The action sits next to the failure in the expandable review detail. A pending request disables the semantic button. Status and error messages are announced, and a linked attempt disables another request from its parent. The inbox displays current status on refresh and shows controlled API reasons for rejected requests. On a network error or timeout, retrying the request safely resolves any attempt already saved.

## 11. Database changes

Alembic `0009_manual_review_retry` follows `0008`. It adds nullable predecessor, initiating connection, and pinned base columns with foreign keys, a unique predecessor constraint, a metadata consistency check and an index for pending manual admissions. Historical rows need no backfill. Downgrade keeps review rows but drops retry lineage and pinned base metadata, so drain pending manual work before downgrading.

## 12. Test evidence

The full backend run passed **563 tests** with **0 failed, 0 skipped, and 0 blocked**.
It enabled `REVIEWPILOT_SECURITY_POSTGRES=1` and `REVIEWPILOT_PERFORMANCE=1` against the verified disposable loopback PostgreSQL/Redis Compose services. It included 34 retry-specific cases, SEC-002/003/004 regressions, the existing REQ-004 tests, and the upgrade/downgrade exercise with legacy rows. GitHub and OpenAI were mocked. Backend JUnit output: `/tmp/reviewpilot-req004a-evidence/backend.xml`.

`npm test` passed **35 tests** with **0 failed, 0 skipped, and 0 blocked**. `npm run build` passed TypeScript and Vite.

| Cases | Automated evidence |
| --- | --- |
| T001–T014, T016, T018–T022 | `backend/tests/test_manual_retry.py`: API acceptance and history, eligibility, live GitHub errors, replay, quota and dispatch recovery |
| T015, T017, T026 | `backend/tests/test_manual_retry.py`: PostgreSQL races across independent sessions, with the webhook and quota admission; existing signed webhook suite |
| T023–T025 | `backend/tests/test_manual_retry.py`: pinned worker retrieval, revocation, screened provider request/result, ambiguous original call accounting, duplicate task no-op |
| T027–T031 | `frontend/tests/review-inbox.test.mjs`, `repository-states.test.mjs`, and `dashboard.test.mjs`: visibility, submission, disabled state, refresh, linked attempts, errors and existing rendering |
| T032 | `backend/tests/test_models.py` and `backend/tests/performance/test_req003.py`: upgrade/downgrade SQL and historical records on disposable PostgreSQL |

## 13. Known limitations

Broker recovery depends on the existing running Celery Beat service and worker availability. Existing recovery republishes queued rows and can mark stale running rows failed; it does not replay paid work. GitHub access and PR state may change between live checks. The dashboard retains its latest-100 view, so linked attempts are clickable when both rows are loaded. No hosted Clerk or GitHub acceptance test, production migration, or live paid call is part of this change.

## 14. Next requirement

REQ-005 — Complete Finding and Report Contract.
