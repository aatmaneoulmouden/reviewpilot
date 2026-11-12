# REQ-009 — Branch and language monitoring policies

## 1. Executive summary

Subscribers can pause automated review and limit eligibility by target branch
and changed source language on the Repositories page. Signed webhook admission,
reconciliation, manual retries, and the worker enforce current policy and GitHub
authorization. Unconfigured subscriptions keep unrestricted filters.

## 2. Original requirements

| Requirement | REQ-009 contribution |
| --- | --- |
| FR-01 — Repository administration | Existing authorized subscribers can configure branch and language rules and pause new reviews. Installation administration stays with the existing GitHub App process. |
| FR-02 — Event ingestion | Signed PR events are filtered before durable queue admission; a target-branch edit can be considered. Existing receipt and snapshot deduplication remain. |
| NFR-001 — Authorization and security | Clerk identity, subscription ownership and a live GitHub App user grant are required. Policy is a preference, never an access grant. |
| AC-001 — Repository configuration and eligible-job creation | Policies are durable; an eligible supported delivery still creates one review job and records its delivery ID. |
| AC-002 — Event processing | Filtered, unauthorized and unsupported events safely skip; valid matching events pass through the existing quota and dispatch controls. |

See the [original specification](../project_requirements.pdf) and the
[REQ-001 traceability matrix](REQ-001-traceability-matrix.md). This change
addresses the REQ-009 portion of these requirements.

## 3. Existing monitoring architecture

A shared Repository is keyed by stable GitHub repository ID. Each user can
select the same repository independently through a MonitoredRepository row
bound to their own GitHubConnection. The signed webhook previously used local
active selections and installation state for intake; the worker and protected
reads verified live grants. The worker pinned base and head commits, and
REQ-008 grouped attempts by snapshot. Reconciliation used live GitHub grants
and shared the webhook admission path. Manual retry authorized the requester
and pinned the current open PR. The dashboard displayed branch/language
metadata and let users replace their monitored selections.

## 4. Policy ownership

Policies belong to MonitoredRepository, the existing per-user subscription.
Only its authenticated owner can configure it, while the subscription is
active and bound to their currently verified connection. The existing GitHub
App owner/admin connection requirements are unchanged. A policy pause stops
that subscriber from sponsoring new reviews and retains the selection for
authorized history. Deselecting a repository removes the subscription and its
preferences under the existing selection behavior.

## 5. Branch matching

Rules apply to the **current target/base ref** from the base repository.
Neither the source branch nor the repository default decides eligibility.
Exact rules are case sensitive. A single trailing `/*` matches all
nonempty names under that slash prefix, including nested branches:
`release/*` matches `release/2026/11` and excludes `release` and
`release-other/2026`. A configured list has 1–32 distinct rules, each at
most 255 characters. The accepted Git name subset excludes ref metacharacters,
empty and dot-prefixed components, trailing periods, and `.lock` components.
Matching uses string equality/prefix, with no shell or user regex.

An edited event identifying a changed target ref is eligible for intake.
Restricted policy reads verify a live open PR by stable base repository ID,
PR number and full head/base SHAs. A stale snapshot is skipped; a branch
renamed or retargeted is evaluated under its current name. Users must edit
exact rules if they want them to follow a rename. Deleted/closed targets that
GitHub can no longer verify do not qualify under explicit filters. A fork's
source ref or repository does not change how the target is evaluated.

## 6. Language matching

At least one changed source file must match the subscription's allowed
languages. The implementation uses the filename suffix, case insensitive,
and requires positive evidence of a text patch from
[GitHub's PR files endpoint](https://docs.github.com/en/rest/pulls/pulls#list-pull-requests-files).

| Language | Recognized suffixes |
| --- | --- |
| Python | `.py`, `.pyi` |
| JavaScript | `.js`, `.jsx`, `.mjs`, `.cjs` |
| TypeScript | `.ts`, `.tsx`, `.mts`, `.cts` |
| Java | `.java` |
| Go | `.go` |

Tests and generated source files follow the same rule as other source files.
A renamed file uses the destination path, and a deleted file can match its
former path if it has a text patch. Patchless renames, binary files,
unsupported suffixes, and extensionless files do not establish a match.
Documentation and configuration changes alone generally do not match; a
source-format configuration file, such as `vite.config.ts`, does. Embedded
languages are classified by the containing file suffix only. When both Python
and TypeScript changed, a Python filter can admit the PR, and the full review
can still include TypeScript. The repository's primary language is ignored.

For a language restriction, ReviewPilot reads at most 40 changed files (the
existing worker file limit), checks the result count, and verifies the live
base/head/ref/count around the files request. Unknown changed-file counts and
over-limit or incomplete data cannot qualify through that subscription.
An unrestricted language policy makes no eligibility files request.

## 7. Shared subscription behavior

If A allows main/Python and B allows develop/TypeScript, a Python PR targeting
main matches A and a TypeScript PR targeting develop matches B. A Python PR
targeting develop matches neither. Both conditions must come from the same
currently authorized subscription. A pause or revocation removes only that
subscriber's contribution. If both match, they still share a single automatic
snapshot attempt. A webhook with an installation ID stays scoped to that
installation. Reconciliation can choose a currently eligible installation;
already admitted work remains scoped to its existing quota installation.
A manual retry uses the requester's subscription and connection. Report
access continues to require each viewer's own live authorization.

## 8. Persistence and migrations

`0014_monitoring_policy.py` adds `policy_enabled` (default true),
nullable JSON branch and language arrays, and a nullable UUID revision.
SQL NULL means unrestricted; explicit empty arrays are invalid. PostgreSQL
checks the shape, maximum array length, and serialized storage size. API
validation checks each entry. Existing uniqueness, foreign keys, and
repository lookup indexes are reused. No review identity changes.

The subscription ID is the initial version token. Each successful update
creates a new opaque token. The existing user and connection row locks
serialize revision comparisons and writes, with no effect on other subscribers'
settings. Removing and recreating the subscription also creates a new initial
token. Migration upgrades and downgrades were tested on disposable PostgreSQL.

## 9. API

- `GET /api/repositories/{github_repository_id}/monitoring-policy` returns the caller's
  `enabled`, `branches`, `languages`, and opaque `version`.
- `PUT` at the same URL replaces those preferences with the supplied current
  version. `null` removes the corresponding restriction. Responses are no-store.
- Clerk authentication is mandatory. No client user or installation ID is
  accepted. Inaccessible or unowned settings return 404, stale writes return
  409, invalid input returns 422, and temporary grant failures return 503.

## 10. Webhook admission

Signature verification, event/body limits, and receipt handling precede
protected PR work. Fresh admission evaluates active subscription grants and
policies before pending capacity checks and row creation. A nonmatching
snapshot returns a safe skip reason and creates no attempt or dispatch.
A transient GitHub failure returns a controlled 503; redelivery and the
existing reconciliation sweep are recovery paths. Permanent exclusion and
unverified or unsupported snapshots safely skip. Existing receipts can still
retry publication of the same previously admitted job. The worker independently
checks its current eligibility before processing.

## 11. Reconciliation, manual retry and worker

Reconciliation calls the same admission function and honors its existing
cursor, request/deadline budgets, quota and backpressure. Dry run logs eligible
candidates and controlled skip or deferral reasons without creating or
dispatching work. Webhook and reconciliation writers still share the semantic
snapshot constraint.

New manual attempts require the requester's live grant and policy against
the current open PR. A policy mismatch returns a safe 409. A queued replay
checks policy for the existing child before republishing; settled replay
returns the existing attempt. Attempt lineage and immutable base/head pins
are preserved.

Queued work and pre-provider stage retries re-evaluate policy before protected
diff processing. A running attempt checks policy again just before the durable
paid reservation; policy writes serialize with that check on connection locks.
Policy changes after reservation do not cancel or replay paid work. Live
authorization is still checked after reservation and throughout validation
and persistence. Validation-only recovery of a paid checkpoint follows live
authorization without reopening the paid decision. Shared review records do
not store another user's rule lists or policy revision.

## 12. Frontend

The Repositories page exposes an editor for saved monitored repositories,
with an enable switch, unrestricted or selected target branches, and
unrestricted or selected languages. It loads and saves using the Clerk token.
Native labels and fieldsets, text errors, status messages and visible focus
support keyboard and assistive technology use. Invalid input is rejected
before save. A conflict keeps the draft visible and requires an explicit
reload before another write. The editor explains any-match language behavior
and that other subscribers have independent policies.

## 13. Security

SEC-002 live access checks remain separate from policy and report reads.
Intake now verifies a live grant for fresh admission. SEC-003 secret
screening, egress sanitization and safe report projection remain in place;
language classification runs locally and sends nothing to the provider.
SEC-004 preserves the signed payload gate, installation quotas,
deduplication, durable paid reservation and ambiguous-call rules. Only
controlled reasons are logged for policy decisions.

## 14. Compatibility

Unrestricted subscriptions still require an authorized active monitor but
have no added branch or language restriction. REQ-004A retry lineage and
current snapshot behavior, REQ-007 bounded retry and partial outcomes, and
REQ-008 review history, finding dispositions and export remain intact.
Pause and policy edits do not modify prior reports or dispositions.

## 15. Automated tests

| Scenario IDs | Evidence |
| --- | --- |
| T001–T009 | Branch parameter cases, unrestricted admission regressions, current target versus head and signed retarget in `test_monitoring_policy.py` and `test_github_webhooks.py`. |
| T010–T017 | Mixed-language admission, repository language ignored, textual rename/delete, test/generated source and documentation, configuration, unknown and binary cases. |
| T018–T024 | Owner-isolated API, no cross-subscription match, shared semantic dedup, pause and verified GitHub revocation. |
| T025–T030 | New sessions read saved values, real PostgreSQL migration round trip, invalid inputs, concurrent conflicts and denied settings reads/writes. |
| T031–T036 | Signed matching and filtered intake, zero reservations for exclusion/outages, dedup and current policy changes before the worker reserves. |
| T037–T043 | Dry-run and admission paths, PostgreSQL webhook/reconciliation race in `test_sec004.py`, requester retry eligibility and PostgreSQL concurrent pause/retry. |
| T044–T050 | Five frontend VM tests cover load/save, validation, denial, stale-write handling, any-match explanation and native control labeling. Browser/screen-reader interaction was not tested. |
| T051–T058 | Existing SEC-002/003/004, manual retry, recovery and history suites, plus a policy pause test preserving authorized history. |

Routine tests used mocked GitHub/OpenAI. The PostgreSQL concurrency and
migration tests used real transactions on disposable loopback PostgreSQL.
No paid provider calls were made.

- Backend regression with `REVIEWPILOT_SECURITY_POSTGRES=1`: 696 passed,
  0 failed, 7 opt-in service cases skipped. All 35 REQ-009 backend cases
  passed, including 3 PostgreSQL cases.
- All 7 opt-in cases passed when run with `REVIEWPILOT_PERFORMANCE=1` and
  disposable PostgreSQL/Redis. The initial burst run reached 100 admissions
  and 400 duplicates but failed its legacy zero-GitHub-call assertion.
  The corrected assertion required exactly 200 grant requests and zero
  provider calls; the burst and Redis outage/recovery rerun passed.
- Unique backend cases across both runs: **703 passed, 0 failed, 0 skipped**.
  Frontend: **52 passed, 0 failed, 0 skipped**; `npm run build` passed.
  Live GitHub App, hosted Clerk/browser, and paid provider checks were not run.

## 16. Performance

Fresh unrestricted intake verifies the installation and user repository
grant. A normal grant check costs two GitHub calls when the repository is
on the first page and credential refresh is unnecessary. Duplicate intake
does not repeat those calls. Branch restrictions add one PR request per
candidate grant; language restrictions add one bounded file page and a PR
recheck. The per-evaluation language set is reused for the same verified
snapshot. Webhook policy verification has a 40-request and 12-second HTTP
budget. Reconciliation uses its existing, separate bounded budget.
Three synthetic bursts of 500 deliveries each produced 100 admissions and
400 duplicates per run. Webhook p95 ranged from 0.87 to 0.93 seconds and
p99 from 1.05 to 1.11 seconds, meeting the local burst gates. Three synthetic
100-job worker runs completed each batch in 56.4–56.7 seconds, with exactly
100 mocked provider calls per run. A concurrent API/worker test completed
all 60 samples; acknowledgement p95 was 2.81–2.85 seconds by workload
class. These samples used mocked external HTTP with real local PostgreSQL,
Redis and Celery; hosted GitHub latency and filtered throughput remain
unmeasured.

## 17. Limitations

Only the listed languages and branch-prefix syntax are supported.
Patchless or oversized changes cannot establish a language match. Policy
changes do not automatically rerun an already attempted snapshot. After a
transient webhook failure, recovery depends on redelivery or enabled
reconciliation. Live GitHub App, Clerk, and hosted end-to-end verification
were outside this local run.

## 18. Acceptance criteria

| Criteria | Status and supporting evidence |
| --- | --- |
| Persist branch and language rules; keep compatible defaults | Passed — API persistence and PostgreSQL migration tests. |
| Define policy ownership; restrict settings reads and writes to authorized owners | Passed — cross-user, live-revocation and unauthenticated API tests. |
| Match target refs; document mixed languages and safely handle unsupported files | Passed — matcher, retarget, changed-file and binary/unknown tests. |
| Isolate subscribers and require one complete match; suppress duplicate paid work | Passed — shared signed webhook and PostgreSQL admission race tests. |
| Enforce webhook and worker policy; reserve no AI attempt for filtered events | Passed — signed intake and worker policy-change tests. |
| Apply current policies to reconciliation and manual retry | Passed — dry-run, admission, retry and concurrent pause tests. |
| Keep history readable under current grants; preserve authorization, quotas and dedup | Passed — history/pause and SEC-002/003/004 regression suites. |
| Expose a usable editor with errors and safe concurrent updates | Passed locally — frontend tests/build and PostgreSQL conflict test; hosted browser verification not run. |
| Implement and execute automated regressions; complete documentation | Passed locally — this report and test runs. |
| No REQ-010 functionality | Passed — scoped diff review. |
| Production readiness | Not Verified — no deployed environment, live GitHub App or hosted browser checks. |

## 19. Modified files

- Model/migration: `backend/app/models/repository.py`,
  `backend/alembic/versions/0014_monitoring_policy.py`.
- Settings and enforcement: `backend/app/repositories/{policy,routes,schemas}.py`,
  `backend/app/github/service.py`, `backend/app/webhooks/{routes,service}.py`,
  `backend/app/reviews/{reconciliation,results,retry,service}.py`.
- Dashboard: `frontend/src/{App.tsx,MonitoringPolicy.tsx,styles.css}`.
- Tests: `backend/tests/test_monitoring_policy.py` and updated signed intake,
  manual retry, history, SEC-004, integration and synthetic performance fixtures;
  `frontend/tests/{monitoring-policy,repository-states}.test.mjs`.
- Documentation: this report.

## 20. Deployment considerations

Apply revision 0014 before deploying code that reads the new columns. Roll out
API and worker together before exposing settings so all execution paths enforce
them. The existing GitHub App Pull requests read grant is used; no new service,
secret or environment setting is needed. Confirm delivery of base retargets and
verify dry-run outcomes in a nonproduction environment before enabling
reconciliation admission. Rollback removes the four policy columns and loses
configured preferences; keep a database backup if they must be restored.
Rolling back enforcement can widen review eligibility, so pause intake and
workers if preserving restrictions is required during rollback.

## 21. Next requirement

REQ-010 — Enforce Data Governance and Immutable Audit History. Not implemented.
