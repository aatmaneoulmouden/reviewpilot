# REQ-011 — Email reports and failure notifications

## 1. Executive summary

ReviewPilot can queue opt-in email for Completed, Partial, and terminal Failed review attempts. PostgreSQL stores the intent in the outcome transaction. Celery delivers from a separate queue after checking current consent, monitoring, Clerk identity, and GitHub access. The email has a short status and a protected link to the exact attempt. Delivery starts disabled.

## 2. Original requirements

| Requirement | Implementation |
| --- | --- |
| FR-06 and AC-005 | Email a minimal status and link to the structured, authorized dashboard report. |
| FR-08 and AC-006 | Notify after a terminal outcome. Existing stage retries, safe failure details and Partial results remain on the review. |
| NFR-001 | Authenticate settings and reports. Check live recipient eligibility and minimize email content. |
| NFR-005 | Commit the outbox with the review. Recover missed publications and bound retries. |
| NFR-008 | Record safe transition, timing and retry metadata in logs, the database and the audit ledger. |

Sources include the [original project requirements](../project_requirements.pdf), [architecture](../architecture.md), [gap analysis](REQ-001-gap-analysis.md), [traceability matrix](REQ-001-traceability-matrix.md) and [implementation backlog](REQ-001-implementation-backlog.md).

## 3. Existing architecture

| Inspection question | Finding |
| --- | --- |
| Terminal commits | The review task commits successful persistence, exhausted validation and exceptions. Dispatch error handling and the recovery sweep can also terminalize reviews. |
| Repeated transitions | Redis messages may repeat. Database review claims fence processing. The outbox independently enforces one row per attempt, event and user. |
| Manual retry | REQ-004A creates a new review ID linked to the failed attempt, often for the same snapshot. REQ-008 stores the version separately. |
| Current authorization | SEC-002 checks the selected user's GitHub App installation, encrypted user credential, signed removals and live repository listing. |
| Subscription ownership | Each user has at most one selection per repository. The selection points to that user's connection and has active and monitoring-enabled flags. |
| Recipient identity | A user is bound to an authentication issuer and subject. Clerk resolves the primary verified address server-side. |
| Preferences | There were no saved email preferences. |
| Durable storage | The unused legacy email table requires a stored address and has no event identity or retry schedule. The new outbox avoids carrying forward those limitations. The legacy table remains compatible with the prior schema. |
| Scheduler | The existing Celery Beat adds a notification scan alongside review dispatch recovery. |
| Provider | Resend supports explicit idempotency keys over a simple HTTPS API. See §8. |

## 4. Notification events

| Review lifecycle | Email event |
| --- | --- |
| Review commits Completed | `completed` |
| Usable analysis survives terminal validation or stage failure | `partial` |
| Terminal failure without usable analysis, including abandoned processing or expired dispatch | `failed` |
| Queued, Running or retry scheduled | No event |
| Manual retry of Failed | New attempt can produce its own outcome. The prior failure remains historical. |
| Same attempt transitions from Partial to Completed | The schema permits both outcome events. Current REQ-007 closes Partial and does not reopen it in place. |
| Superseded version | Its attempt may still produce a notification. The link always opens the attempt that produced the event. |

The change does not backfill events for historical review rows.

## 5. Recipient eligibility

The transition transaction selects active, monitoring-enabled subscribers who opted into the outcome. Each delivery rechecks the subscription and preference and resolves the primary verified address for the account's Clerk issuer and subject. The live address must match the verified identity last synchronized in ReviewPilot. A changed primary address becomes eligible for future notifications after the user signs in with it. The worker checks current GitHub authorization immediately before submission, using the subscriber's own installation and credentials. A shared repository can produce separate intents for several subscribers. The trusted local user key and unique normalized account email prevent duplicate recipient identities.

Monitoring branch and language rules govern review admission. Notification eligibility uses the active, enabled subscription for the reviewed repository and does not reevaluate historical code under current branch and language rules.

## 6. Notification preferences

Preferences apply to the user's monitored repositories. The master flag defaults to off. The three outcome checkboxes default to selected so opting in explicitly enables those outcomes unless the user changes the selections. Existing accounts need no backfill.

Revision zero represents the implicit defaults. Updates use the signed-in user row lock and require the saved revision. A conflict returns HTTP 409. The frontend reloads the saved revision and retains fields edited in the local draft, taking newer server values for untouched fields.

## 7. Durable delivery architecture

The review task inserts intents with an INSERT SELECT and a unique constraint, then commits the review and intents together. A best-effort wake-up publishes after commit. Beat scans every 60 seconds. Each scan uses `FOR UPDATE SKIP LOCKED`, reserves up to 25 due rows for 90 seconds and publishes task IDs to `notifications`. Missed or expired broker tasks become eligible again after the reservation expires.

Each delivery stores a 180-second sending marker before provider submission. It checks the marker again while locking the user, review and notification and keeps the database locks through the bounded GitHub check and provider call. A process loss leaves the marker available for recovery. The worker uses the review lock before the outbox lock to coordinate with governance purge. Celery task limits and a dedicated worker bound resource usage. Notification tasks have no review requeue or AI provider path.

## 8. Email provider

Resend provides a send-only API key, verified domain, provider acceptance ID, rate-limit headers and dashboard status. Its documented 24-hour idempotency window supports recovery from uncertain submissions. The published free tier lists 100 messages per day and 3,000 per month, and its published standard retention is 30 days. Confirm plan limits, provider data handling and approved retention before enabling. The application uses the existing HTTP client dependency. [Resend idempotency](https://resend.com/docs/dashboard/emails/idempotency-keys) · [Resend API errors](https://resend.com/docs/api-reference/errors) · [Resend pricing and retention](https://resend.com/pricing)

Amazon SES offers verified identities and usage-based delivery, but documents potential duplicate sends after timeout or server errors. SendGrid provides API keys, sender authentication and event reporting. Its reviewed Mail Send interface did not document a send-idempotency key. These differences favored Resend for recovery without adding another SDK or infrastructure service. [Amazon SES delivery errors](https://docs.aws.amazon.com/ses/latest/dg/troubleshoot-error-messages.html) · [SendGrid Mail Send](https://www.twilio.com/docs/sendgrid/api-reference/mail-send/mail-send)

The mock adapter returns synthetic acceptance without network delivery. Missing or invalid provider configuration disables delivery. The mode recorded at intent creation prevents an off or mock backlog from being submitted to Resend after activation.

## 9. Retry and idempotency

The attempt, event and user unique constraint applies to the only supported channel, email. The outbox UUID is the stable provider key. Default policy is five attempts, 30-second exponential backoff capped at 30 minutes, up to 25% jitter, and a 12-hour delivery window. The maximum configurable age is 23 hours, within the provider's 24-hour idempotency window. A valid Retry-After acts as a lower bound. If the deadline would be exceeded, the delivery is terminalized.

Known connection and rate-limit failures can retry. Permanent rejection closes delivery. A lost response, 5xx, malformed success or crashed send can mean possible acceptance. A replay requires an idempotent provider, the same key and a matching keyed digest of the request. Changing the sender, destination, template, key or provider can make the prior send unresolved. The worker records `ambiguous` in that case, on key conflicts, or when uncertain retry is exhausted. Resend returns an ID on accepted submissions. Without a provider ID, this implementation uses same-key recovery and does not claim physical exactly-once delivery.

## 10. Email content and security

Plain text and HTML use fixed outcome text and an escaped link built from a trusted configured origin and attempt UUID. The templates have no repository names, PR titles, diffs, finding bodies, raw evidence, tracking assets or authentication tokens. The failed template notes that the dashboard may offer a manual retry. The Partial template says a processing stage could not complete. The link follows Clerk sign-in and calls the existing review detail endpoint, which checks live GitHub authorization again.

## 11. Database changes

Migration `0016` adds `notification_preferences` and `review_email_outbox`. It adds foreign keys, a logical uniqueness constraint, event and state checks, a due-state index and a recipient index. Existing tables and legacy rows are preserved. The new outbox foreign keys also support deletion of an attempt or user. Downgrade removes the two new tables and their data.

## 12. API changes

`GET /api/notification-preferences` returns `enabled`, `completed`, `partial`, `failed`, `revision`, `updated_at` and `delivery`. Delivery configuration is reported as `available`, `unavailable` or `mock`. It is a configuration indicator, independent of an individual account's current repository authorization.

`PUT /api/notification-preferences` requires the four boolean choices and the last observed integer revision. Both endpoints use the existing authenticated user dependency. Unknown fields and invalid values return a sanitized 422. A stale revision returns 409. Responses use private no-store caching. There is no recipient address field in the update schema or delivery-status listing.

## 13. Frontend changes

Settings shows four labeled native checkboxes, loading and save states, accessible error feedback and configuration availability. The component displays the signed-in user's primary email when Clerk marks it verified. Failed updates preserve the draft. Valid `/reviews?review=<uuid>` links select the attempt directly and preserve a local return destination during sign-in.

## 14. Governance integration

Preference changes, eligibility suppression, provider acceptance, terminal failure and stranded send recovery produce typed audit entries. The notification audit rows are available through operator database access. Repository audit endpoints do not expose recipient-specific rows. Outbox rows are dependent data in REQ-010 preview and purge. Outbox data contains safe identifiers, state, timing, attempt count, bounded codes and the provider acceptance ID. The keyed request digest is cleared at terminalization. No address or body is stored in the outbox or audit. User preferences are account settings and persist across a repository purge. Provider copies, delivered mail and backups are external retention surfaces.

## 15. Security verification

SEC-002 coverage includes live repository revocation before send and protected report access after revocation. SEC-003 coverage includes synthetic secrets and untrusted markup omitted from templates and logs. SEC-004 coverage includes duplicate review protection and one paid analysis when a Partial outcome's notification fails. The existing suites run alongside those tests.

## 16. Functional regression

REQ-004A through REQ-010 suites cover linked retry, report/finding contracts, validation, lifecycle recovery, historical versions and dispositions, monitoring policies and governance. REQ-011 adds real task-transition coverage for Completed, Failed, transient retry, abandonment and Partial. The Partial integration test verifies the finding IDs and validation report after provider rejection.

## 17. Automated test results

| Suite | Passed | Failed | Skipped | Blocked |
| --- | ---: | ---: | ---: | ---: |
| Backend with disposable PostgreSQL and Redis | 761 | 0 | 7 | 0 |
| Frontend component and regression tests | 57 | 0 | 0 | 0 |
| TypeScript and Vite production build | 1 | 0 | 0 | 0 |

The seven skips are existing opt-in load and real-service scenarios gated by `REVIEWPILOT_PERFORMANCE`. The backend emitted one existing Starlette TestClient deprecation warning. Migration SQL generation and local migration are covered in the backend total. `alembic heads` reported `0016 (head)`. Hosted and manual checks that were not run are listed in §18.

Backend coverage includes normal and interrupted review transitions, multi-user and attempt deduplication, preferences, authorization, current Clerk email verification, broker failure, acceptance, retry, rate limiting, ambiguity, deletion and privacy. Frontend tests exercise load, conflict, saving, status and exact-attempt links with mocked API calls.

## 18. Real-service verification

A disposable PostgreSQL schema was migrated through head with synthetic legacy data. Real row locking was exercised by two sessions with a blocked provider call. A real loopback Redis test simulated an unavailable broker endpoint, confirmed committed intent survival, then published and consumed the recovered Celery envelope using a unique queue. The task handler was invoked twice on the received envelope. The provider remained mocked. Recovery after a simulated worker loss was verified by rolling back the in-flight transaction and invoking delivery in a new session.

Hosted Clerk and GitHub, real provider delivery and a production-like worker process kill plus Beat restart were not exercised by the notification tests. The frontend checks used component tests and a production build. A hosted sign-in redirect and browser keyboard pass were not run.

## 19. Performance and reliability

Use one dedicated notification worker with concurrency 2 and one shared Beat instance. Delivery tasks are limited to 60 per minute per worker, with a 90-second soft and 100-second hard limit. The GitHub grant check is limited to 25 requests and 25 seconds per service instance. Provider HTTP timeout defaults to eight seconds. The dispatch task runs a batch of at most 25, with a 30-second hard limit.

Logs include safe intent counts, dispatch batch size, outcome, retry count and elapsed seconds. Operators can query current backlog by grouping `review_email_outbox` by `state` and inspect `next_attempt_at` for delayed jobs. Compare acceptance timestamps to creation timestamps for time-to-acceptance. `missing_grant` identifies authorization suppression. These are application logs and database diagnostics. No metrics exporter was added. Production throughput has not been measured.

## 20. Limitations

An external authorization change can race the last live check. Minimal email content limits disclosure if it does. Provider acceptance does not establish inbox delivery. Bounce and complaint processing, provider webhook ingestion, and a delivery center are outside this implementation. Live delivery requires the configured Clerk tenant and a primary email that matches the synchronized local account. Configuration changes that alter an uncertain request intentionally prevent replay.

## 21. Deployment prerequisites

1. Keep `NOTIFICATION_EMAIL_PROVIDER=off` while applying Alembic revision `0016` and updating the API, workers, Beat and frontend. Run the migration in staging first.
2. Keep existing `DATABASE_URL`, `REDIS_URL`, GitHub App variables, `AUTH_PROVIDER=clerk`, `AUTH_ISSUER` and `CLERK_SECRET_KEY` available on the relevant workers. Set `NOTIFICATION_APP_URL` to the trusted HTTPS frontend origin.
3. Verify the sender domain with Resend, confirm provider privacy and retention terms, and provision a restricted sending key. Configure `NOTIFICATION_EMAIL_FROM` and `NOTIFICATION_RESEND_API_KEY` server-side. Use consistent notification configuration on the API and workers. Do not put a provider credential in a `VITE_*` variable.
4. Optional server settings are `NOTIFICATION_MAX_ATTEMPTS`, `NOTIFICATION_BASE_DELAY_SECONDS`, `NOTIFICATION_MAX_DELAY_SECONDS`, `NOTIFICATION_JITTER_PERCENT`, `NOTIFICATION_MAX_AGE_SECONDS` and `NOTIFICATION_TIMEOUT_SECONDS`. Defaults are in `backend/.env.example`.
5. Start the review worker with `celery -A app.celery_app:celery_app worker -Q celery --loglevel=INFO` and the email worker with `celery -A app.celery_app:celery_app worker -Q notifications --concurrency=2 --loglevel=INFO`. Start one `celery -A app.celery_app:celery_app beat --loglevel=INFO`. Keep existing review worker concurrency and deployment controls. A general worker without `-Q` may consume the notifications queue.
6. Verify staging with `NOTIFICATION_EMAIL_PROVIDER=mock`. Exercise settings, a terminal review, acceptance state, provider-disable messaging and report access after revocation. For an authorized real test, use a verified sender and approved opted-in test account, switch staging to `resend`, create a new test attempt, and verify provider acceptance and the received report link.
7. Activate with `NOTIFICATION_EMAIL_PROVIDER=resend` after approval and staging checks. To roll back delivery, set the mode to `off` across the API and workers and restart notification consumers. Keep migration `0016` applied to preserve preferences and evidence. A downgrade requires explicit approval because it deletes the new data.

## 22. Acceptance criteria

| Criterion | Result | Evidence |
| --- | --- | --- |
| Completed intents | Passed | Real review task transition test |
| Partial intents | Passed | Validation failure and paid-analysis integration test |
| Terminal failure intents | Passed | Failed and abandoned review task tests |
| No premature terminal failure email | Passed | Transient retry test |
| Persist preferences | Passed | Fresh-session read |
| User can change own preferences | Passed | Authenticated API test |
| Verified trusted recipient | Passed | Mocked Clerk primary verification and send-gate tests |
| Live authorization before send | Passed | Mocked GitHub authorization and revoke tests |
| Unauthorized recipient suppressed | Passed | Suppression state and audit test |
| Shared subscriptions | Passed | Multi-recipient and category opt-out test |
| Durable intent | Passed | PostgreSQL insert and Redis failure recovery tests |
| Background delivery | Passed | Celery routing, real Redis envelope and worker handler |
| Redis failure survives | Passed | Unavailable endpoint followed by loopback broker recovery |
| Configurable provider abstraction | Passed | Resend and mock adapters |
| Missing credentials fail safely | Passed | Disabled and invalid config tests |
| Bounded retry | Passed | Retry and exhaustion tests |
| Explicit ambiguity handling | Passed | Lost worker, changed payload and provider conflict tests |
| Logical deduplication | Passed | Database uniqueness and concurrent claims |
| Private source and secrets omitted | Passed | Synthetic content and log test |
| Safe HTML | Passed | Fixed markup, origin validation and synthetic HTML injection test |
| Authenticated, authorized report links | Passed | Detail API and exact-attempt frontend tests |
| Email failure preserves review | Passed | Outcome, findings and validation evidence tests |
| Email failure does not repeat paid AI | Passed | Partial integration with one analysis call |
| Frontend settings | Passed | Component tests and production build |
| Governance retention and deletion | Passed | PostgreSQL dependent deletion and governance regressions |
| Appropriate audit events | Passed | Preference and suppression audit tests |
| SEC-002/003/004 regressions | Passed | Existing backend suite |
| REQ-004A through REQ-010 regressions | Passed | Existing backend and frontend suites |
| Backward-compatible migration | Passed | Offline SQL and migrated synthetic legacy row |
| Automated tests implemented and executed | Passed | §17 |
| Implementation report and deployment prerequisites | Passed | This report |
| REQ-012 excluded | Passed | REQ-011 changes only |
| Hosted delivery and operational readiness | Not Verified | Requires staging verification and approved real delivery |

## 23. Modified files

- Backend models and migration in `backend/app/models/notification.py`, `backend/app/models/__init__.py` and `backend/alembic/versions/0016_review_email_outbox.py`.
- Outbox, provider, delivery, Celery tasks and preference routes in `backend/app/notifications/`. Lifecycle and registration changes in `backend/app/reviews/tasks.py`, `backend/app/celery_app.py` and `backend/app/main.py`.
- Identity and governance changes in `backend/app/auth/providers.py`, `backend/app/governance/audit.py`, `backend/app/governance/retention.py` and `backend/.env.example`.
- Settings and exact report link in `frontend/src/NotificationSettings.tsx`, `frontend/src/App.tsx`, `frontend/src/ReviewHistory.tsx` and `frontend/src/styles.css`.
- Regression changes in `backend/tests/conftest.py`, `backend/tests/test_notifications.py`, `backend/tests/test_models.py`, `backend/tests/test_review_tasks.py`, `backend/tests/test_review_recovery.py`, `frontend/tests/notification-settings.test.mjs`, `frontend/tests/repository-states.test.mjs` and `frontend/tests/review-history.test.mjs`.

## 24. Next requirement

REQ-012 — Quality Metrics and Final Acceptance.
