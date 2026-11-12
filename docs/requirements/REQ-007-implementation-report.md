# REQ-007 — Stage Retry, Partial Outcomes, and Reconciliation

## Pre-implementation inspection

No AGENTS.md is present in this checkout or its parent directories. The root README is a scaffold; the backend README and the REQ-003 through REQ-006 and SEC-002 through SEC-005 reports describe the actual application. The original project requirements call for prompt signed intake, retry of transient failures, partial results and recovery from missed events.

* The database lifecycle is Queued → Running → Completed or Failed. The review row is the attempt identity; a manual retry creates a child row, never resets its parent.
* Signed opened, synchronize and reopened events select a monitored installation, acquire the repository lock, deduplicate both delivery and PR/head, then commit before dispatch. Manual retry uses the repository lock, live PR state and a unique parent constraint. The inbox and retry route are scoped by live GitHub access.
* The worker atomically claims Queued, checks grants, retrieves a pinned diff and optional repository context, screens model input, reserves the unique per-review paid ledger entry, invokes the provider, verifies output and runs optional isolated validation. It persists the report in a transaction. Incomplete validation can currently be marked Completed; a hard stop can lose all usable analysis.
* The paid reservation commits before HTTP. Releasing its concurrency lease never refunds usage. There are no automatic provider HTTP retries. Provider timeout or worker loss after reservation cannot prove a request was unpaid.
* Redis carries Celery delivery and results; the database owns work identity. Celery prefetch is one, acknowledgment defaults to early, tasks have 270s soft/300s hard limits, and the SQLAlchemy pool checks connections before use. Publication uses a 60s lease. Broker errors clear the lease. Beat runs recovery every minute; it republishes queued rows and terminalizes running rows older than 15 minutes. There is no pending cap or missed-event scan.
* Retry only typed transient GitHub failures before paid reservation and explicitly unavailable isolated validation before any tool execution. A pre-paid restart must reauthorize and preserve pinned inputs. Validation needs a durable AI checkpoint so retries cannot replay paid work. Unknown failures, policy denials, invalid output, and ambiguous provider or tool execution are not automatic retries.
* Keep verified findings and provenance in the existing report fields, add Partial for incomplete required validation, and retain the existing validation report contract. Disabled and inapplicable validation remain successful outcomes.

## Executive summary

REQ-007 adds database-owned retry schedules, controlled terminal diagnostics,
bounded GitHub reconciliation, admission caps, and a Partial outcome. AI
findings are screened and saved before enabled independent validation. A
validation retry can resume with the same findings without invoking OpenAI.
Reconciliation is off by default.

## Original requirements and gaps

FR-02, FR-08, NFR-005, NFR-008, and AC-002/003/006 cover intake, resilience,
observability, lifecycle and failure handling. The REQ-001 backlog identified
the gaps described in the pre-implementation inspection. Notification delivery,
review dispositions and branch/language configuration remain outside REQ-007.

## Existing and updated review lifecycle

The existing four states retain their names and historical meaning. A scheduled
retry remains Queued and has a separate eligibility timestamp. Processing is
shown as Running. Terminal statuses are immutable; explicit recovery creates a
new review attempt.

```mermaid
stateDiagram-v2
    [*] --> Queued: durable admission
    Queued --> Queued: dispatch retry scheduled
    Queued --> Running: atomic due claim
    Queued --> Failed: dispatch exhausted, no AI result
    Queued --> Partial: dispatch exhausted after AI checkpoint
    Running --> Queued: eligible stage retry scheduled
    Running --> Completed: required stages succeeded or inapplicable
    Running --> Partial: usable AI checkpoint, required validation incomplete
    Running --> Failed: terminal failure without usable analysis
    Failed --> [*]
    Partial --> [*]
    Completed --> [*]
    note right of Failed
      Authorized manual recovery creates a separate Queued attempt.
    end note
```

## Stage definitions

The review row is the attempt identity. Recovery metadata tracks dispatch,
authorization, diff retrieval, repository context, input screening, provider,
output verification, persistence and validation. It records the current stage,
stage state, first/latest start, completion, failure and retry timestamps,
retry counts, and safe categories/codes. The worker claim token fences result
and failure writes; the dispatch lease fences publication failure handling.
Validation correlations and evidence remain in the existing validated report.

## Failure classification policy

| Category | Policy |
| --- | --- |
| Transient | Retry broker publication, typed GitHub outages and rate limits with a known retry time, or an unavailable validation executor before any tool jobs. Storage errors are classified but not replayed without a proven safe checkpoint. |
| Permanent | Denied grants, changed snapshots, policy and screening failures, quotas, invalid output, and definite provider rejections are terminal for the attempt. |
| Ambiguous | Provider transport failures, provider 5xx and a stale worker with a paid reservation and no report checkpoint cannot establish that the operation was unpaid. No automatic provider replay. |
| Unknown | Unrecognized errors and incomplete tool execution are terminal. Evidence from completed tools is retained when a valid report is available. |

## Automatic retry policy

Default limits are three retries per stage, eight total, and a one-hour age
limit. The delay starts at 15 seconds, doubles, caps at 300 seconds, and uses
up to 25% downward jitter. A known upstream rate-limit reset is a minimum delay
and must still fit the age limit. Celery Beat checks due rows every minute;
timestamps are earliest eligibility, not guaranteed start times. The DB
claim rejects early duplicate deliveries and serializes workers. A pre-paid
resume fetches the necessary context again under fresh grants. The observed
base is persisted before comparing commits; old rows without a base can
pin it only after their first successful PR metadata response. Validation
retries reload the pinned changed-file scope from GitHub; raw source is never
used as a durable checkpoint.

## Paid provider idempotency

The existing unique SEC-004 reservation is committed before HTTP, and a live
grant is verified after reservation, immediately before egress. Usage is not
refunded on an ambiguous or abandoned attempt. A successful checkpoint stores
only screened analysis and provenance. Validation recovery does not enter the
provider path. A post-reservation storage failure without a checkpoint may
lose usable output; the system does not infer that it can replay the call.

## Dead-letter architecture

Terminal diagnostics live on the attempt row and use its UUID as the
dead-letter identity. They include stage, category, code, retry count, first
and last failure times, terminal reason and disposition. A failed attempt is
a candidate for authorized manual retry; Partial keeps the usable result and
does not offer a paid rerun. A successful recovery admission keeps the original
diagnostic and records its resolution time, actor and child attempt. No raw
exception, credential, diff or model payload is stored in recovery metadata.

## Recovery authorization

REQ-004A remains the recovery action. It checks the caller's current
subscription and live repository grant, open/unmerged PR state, capacity,
quota and conflicting active or successful work. It creates one child per
failed source; repeated requests resolve that child after authorization. The
inbox performs live access checks before returning reports or diagnostics.
There is no unrestricted task replay or operator endpoint.

## Missed GitHub event reconciliation

The task starts only when explicitly scheduled. It enumerates monitored
repositories under live grants, fetches bounded pages of ten open PRs and
rechecks each missing snapshot under the repository admission lock. It
recognizes new PRs and new heads and uses the same semantic identity as
opened, synchronize and reopened webhooks. Equivalent failed, paid,
active, partial or completed attempts are not recreated. Admission stores
the base and head and uses the existing durable dispatch scheduler. The
single checkpoint stores a repository cursor, PR page and offset, and a fenced lease.
Default pass limits are three page visits, 30 PRs, 60 GitHub requests,
three admissions and a 40-second HTTP budget. A rate limit pauses the scan
until its reset or a bounded fallback. Dry run logs candidate fingerprints
and counts without creating review rows or sending paid work.

## Backpressure and admission controls

The same transactional guard caps Queued and Running work at 25 per
installation and 250 globally by default. It serializes count and insert
using a reserved quota lock row. Duplicate requests are recognized before
capacity checks. New work rejected for capacity receives HTTP 429 with a
Retry-After header. A signed event is acknowledged only when admitted or
intentionally ignored. Broker failure after commit returns a safe 503;
bounded backoff and the existing Beat scheduler own subsequent publication.
Reconciliation also checks the existing paid and active installation limits
before admission. Dispatch drains at most 25 rows per pass by default.

## Partial review semantics

Partial means verified AI results are available, including valid zero-finding
output, and required independent validation did not complete. Findings
retain their IDs, evidence, impact, confidence and pinned references.
Completed or inapplicable validation has its own result; disabled or
inapplicable validation does not force Partial. Incomplete tool runs retain
available evidence and honest assessment status. A required failure before
usable output is Failed when retries are unavailable or exhausted.

## Database and migration changes

Alembic 0012 adds recovery metadata, claim token, retry timestamp, pinned
base, a reconciliation source marker, recovery/pending indexes and the
scheduler checkpoint. It extends the review status check constraint. The
migration does not rewrite historical reviews, findings, provenance, manual
retry relationships or validation evidence. Existing semantic and paid
operation constraints remain in force.

## API changes

Authorized inbox responses add optional recovery data with stage states,
safe codes, categories, retry counts, next eligibility in UTC, unavailable
sections, disposition and linked recovery attempt. The trigger source can be
reconciliation. The report verification contract now accepts Partial when
findings and provenance are consistent. Historical unverified reports
remain unverified. The manual retry response remains backward compatible.

## Dashboard changes

The inbox labels Partial and Retry scheduled, announces status as text,
shows an eligible retry time, and keeps verified findings and any validation
evidence visible on Partial reports. Failed rows retain their explicit
retry action. Completed and active rows have no recovery action. Overview
finding counts include verified Partial reports.

## Security regression assessment

The mocked regression suite exercises grant revocation, signed webhook
deduplication, screening, quota and paid-attempt rules, pinned context,
manual retry, finding contracts, and the isolated validation boundary.
Delayed processing rechecks access. No recovery path runs repository code
in FastAPI or the Celery process. The reconciliation client is read-only
against GitHub and never forwards repository data to an AI provider.

## Real-service verification

Disposable PostgreSQL and Redis were unavailable on the isolated loopback
ports, and the Docker socket was inaccessible. PostgreSQL concurrency and
real Redis/Celery failure injection, approved live GitHub verification and
an authenticated browser workflow were not verified. Offline PostgreSQL
upgrade and downgrade SQL generation succeeded; no migration was applied
to a database. Automated frontend checks are static component rendering and
application behavior tests, not browser automation.

## Performance and operational considerations

Recover and reconcile tasks are bounded. Per-installation admission limits
protect capacity, but dispatch remains oldest first and does not implement
strict round-robin fairness or inspect Redis queue depth. The global lock
and count queries should be measured under production-like load. Outcome
logs supply safe stage, retry, terminal, duplicate, saturation, reconciliation
and processing duration events. The database can also report dead-letter
backlog and recovery disposition; no metrics backend was added.

## Automated test results

Backend pytest: **639 passed, 0 failed, 16 skipped**. All 16 skips were
service-dependent cases (nine PostgreSQL concurrency cases and seven
performance/service cases). Frontend Node tests: **42 passed, 0 failed,
0 skipped**. The frontend production build and offline Alembic upgrade
and downgrade SQL checks passed. The live GitHub and authenticated browser
verification workflows were not run.

The backend tests use SQLite and mocked GitHub/OpenAI HTTP by default.
The concurrent validation claim test uses independent SQLite sessions.
Opt-in PostgreSQL cases cover the due claim and competing webhook and
reconciliation admissions. No paid OpenAI call was made.

## Known limitations

* Long-lived upstream outages, old queued rows, and unsupported validation
  snapshots may require a new authorized attempt or a manual PR review.
* Reconciliation identifies current open heads, not webhook history or
  transient head versions no longer present. Installations requiring more
  grant pages than the configured request budget may need a larger budget.
* Automatic retry does not replay isolated jobs with a potentially ambiguous
  execution outcome. It does not selectively rerun tools after evidence is
  written. No approved remote validation executor is provisioned by REQ-007.
* Production readiness remains open pending disposable service and browser
  verification; the automated suite does not establish deployment health.

## Acceptance criteria

Local implementation and automated evidence cover stage tracking, bounded
retry, paid-call safety, terminal diagnostics, controlled manual recovery,
opt-in reconciliation, pending caps, Partial reports and the authorized API
and dashboard. Do not treat PostgreSQL/Redis/Celery failure injection, live
GitHub authorization or browser acceptance as passed. No REQ-008 features
or user notifications were added.

## Modified files

- Backend: `app/reviews/{admission,reconciliation,recovery,tasks,service,results,quotas,retry,routes}.py`,
  `app/github/service.py`, `app/webhooks/{schemas,service,routes}.py`,
  `app/models/{common,review}.py`, `app/celery_app.py`, migration 0012 and
  `.env.example`.
- Frontend: review inbox, dashboard counts, status styling and inbox tests.
- Verification: focused recovery tests and relevant webhook, retry, validation,
  API, migration and security regression cases.

## Deployment configuration and rollout considerations

1. Verify 0012 and the opt-in suites against disposable PostgreSQL, Redis and
   workers. Confirm existing queued work is within the configured age horizon
   or drain it before enabling the new scheduler behavior.
2. Drain old workers, apply 0012 with authorized migration access, and roll
   out the API, worker and dashboard together. Run a single Beat service
   with the same DB and Redis configuration and keep reconciliation off.
3. Tune caps and retry settings from the sample environment file. Monitor
   retry exhaustion, Partial rate, queue delay and failed dispatches.
4. Enable `REVIEW_RECONCILIATION_MODE=dry_run` on Beat and worker and review
   candidate counts, live-grant failures and rate limits. Set it to `admit`
   only after deciding on additional paid volume and quota headroom.
5. To stop new reconciliation, switch the mode to `off`. To roll back code,
   drain work and use a build that can still read Partial rows. The downgrade
   constraint intentionally rejects a downgrade when Partial rows exist;
   preserve reports and diagnostics rather than rewriting them.

## Next requirement

REQ-008 — Review Versions, Searchable History, and Human Dispositions.
It was not implemented.
