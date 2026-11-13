# REQ-010 implementation report

## 1. Executive Summary

ReviewPilot can represent and preview prospective repository retention, append scoped security audit events, and purge the review history of an eligible logical pull request through an explicitly enabled PostgreSQL-backed worker. Local administrators with a live repository grant can inspect retention and audit history and preview deletion in Settings. Automatic execution defaults to off. No organizational retention policy was supplied or activated.

## 2. Original Requirements and Gap Analysis

The original project requirements specify immutable audit logs, least privilege, private-content controls, configurable retention and deletion, and privacy-aware observability. REQ-001 identified missing purge, residency and broad audit mechanisms under NFR-001, NFR-002, NFR-003, NFR-008, AC-007 and AC-008. Current code already had live GitHub grants, credential revocation, redaction, durable paid-attempt accounting, searchable history and export, and append-only finding decisions. The checked-in README still describes the initial scaffold. The current code, migrations, architecture and prior REQ/SEC reports describe the implemented paths. [Original requirements](../project_requirements.pdf) · [REQ-001 backlog](REQ-001-implementation-backlog.md) · [Architecture](../architecture.md)

## 3. Data Inventory and Classification

The [governance policy](../security/REQ-010-data-governance-policy.md) inventories identities and credentials, repository metadata, review history and dispositions, context, validation, operations and audit data. Classifications cover identifiers and provenance as well as content. Application-owned review artifacts are primarily in PostgreSQL. Live authorization and context cross GitHub, authentication crosses Clerk, screened AI context crosses OpenAI, Celery uses Redis, and the web tier proxies through Cloudflare to Render.

## 4. Retention Policy Model

Repository revisions support one category, `review_history`, and one start event, `attempt_created`. Each revision includes a duration, state, UTC effective date and approval metadata. The trusted publication service requires a draft before approval and matching approved terms before activation. Activation inherits approval metadata. The latest revision governs. A draft or approved revision halts execution and a future active revision is scheduled. Missing policy is visible. Hypothetical preview accepts a caller-supplied age for comparison. The approved evaluation requires every attempt in the PR to fall within the prospective scope and meet the age threshold.

## 5. Required Organizational Approvals

Approve duration and start event, logical-PR scope and permanent admission fence, historical-data handling, holds and release authority, operator/deletion authority, retained audit and operational metadata, legal or contractual obligations, provider retention, geography, copies and export handling. Formal approval must precede activating any actual policy or changing hosted settings. Current code uses the existing locally assigned Admin role for privileged web reads and trusted operator attribution. The organization still needs to designate its policy and deletion approvers.

## 6. Authorized Deletion Architecture

A privileged read-only preview identifies one PR by repository and number, shows counts and eligibility, and lists retained and external data. Preview leaves review and governance records intact. Existing authentication synchronization or credential rotation may still occur when verifying a live grant. The server requires Clerk-authenticated local Admin and a current GitHub grant through a monitored selection. The trusted retention worker requires an explicit execution flag, PostgreSQL, the current active policy and an eligible scope. It locks the repository, PR and attempt rows before rechecking policy and status. Ordinary web users have no destructive request or confirmation endpoint.

## 7. Dependent Artifact Cleanup

A successful transaction deletes review attempts, versions, findings, finding decisions and rationale, normalized evidence, embedded context/validation/retry/dead-letter data and notification bookkeeping. It retains repository monitoring, PR metadata, paid invocation references, hashed delivery receipts and content-free audit records. Cross-PR dependencies and active work exclude a target. The PostgreSQL decision-history trigger requires an active policy, a fenced PR and a deletion-request event inserted by the same transaction before permitting scoped DELETE. Direct updates and truncation stay guarded.

Validation runs and historical tool reports require fresh, scoped operator evidence of external cleanup. The operator supplies an opaque evidence ID after independent verification. Starts after attestation invalidate it. There is no configured production executor or external deletion API in this checkout. Client-downloaded exports, backups, platform logs and third-party copies require their own policy and lifecycle evidence. A purge reports completion for application review history only.

## 8. Retention Enforcement

`REVIEW_RETENTION_MODE=off` is the default. `preview` enables scheduled aggregate dry runs and `execute` enables approved enforcement. The worker scans a maximum of 25 logical PR candidates per pass and excludes PRs over 250 attempts, holds, ongoing work and unverified tool cleanup. Repository, history and audit indexes support lookup. Scans and statements have PostgreSQL timeouts, and work is committed one PR at a time. An interrupted transaction rolls back. A failed transaction is followed by a content-free failure event when the database is available. Failed targets are held out of the next hour of automatic scans. The durable PR fence and retained paid/delivery references make replay safe.

A disposable PostgreSQL sample used 100 eligible PRs with one attempt each and 1,000 initial audit events. Across 20 samples the median audit append and commit took 2.94 ms, a 25-event repository page took 1.65 ms, and a 25-candidate scan took 18.22 ms. One 25-PR purge pass took 551.30 ms with zero failed cleanup operations. This sample used local connections and a small synthetic dataset.

## 9. Audit Event Model

Events contain an ID, schema version, database timestamp, actor kind and optional local UUID, repository/installation scope, target type and opaque reference, action, outcome and safe reason. Correlation UUIDs link validation start and end, signed delivery events, finding decisions and successful retention changes. Audit rows have no FK to review content and carry no arbitrary payload or diagnostic text.

## 10. Audit Immutability and Database Privileges

Migration `0015` installs a PostgreSQL statement trigger that rejects audit UPDATE, DELETE and TRUNCATE and an insert trigger that assigns wall-clock timestamps. It revokes mutation grants from PUBLIC. The web app has read routes only. PostgreSQL tests exercise an insert/read role and the trigger even under the migration owner. Production should use a runtime role with SELECT/INSERT and separate schema ownership. A database owner or sufficiently privileged administrator can change schema and triggers. Independently administered or externally verifiable retention has no approved policy or deployment evidence.

## 11. Event Coverage

- Authorization covers connection changes, signed installation changes, signed repository addition/removal and governance attempts with missing GitHub grants. Signed receipt deduplication avoids repeated change events.
- Configuration covers monitored selection, enablement, branch rules and language rules. Audit and mutation share a transaction. Static validation tool policy ships with source and has no runtime policy-edit event.
- Validation covers an actual tool start and its observed terminal result. The PostgreSQL worker appends these in independent transactions so the primary transaction can retain its live grant and claim locks. An interrupted execution can have only a start event.
- Disposition events reference the existing decision UUID. The decision and its link share a transaction. Idempotent requests reuse the prior record.
- Governance covers policy revisions and approval, holds, verified external cleanup, successful purge requests and completion, and safe failure outcomes.

## 12. Audit Access Authorization

A local Admin must also pass current GitHub checks for an active monitored repository. Reads return repository events within the allowed installation scope, own connection events, and system installation changes for that installation. The API bounds pages to 50 events, uses a stable timestamp/ID cursor, and accepts scoped event type, resource type, actor, outcome and date filters. Global audit browsing and audit mutations are absent from the public API. Denial records do not disclose guessed repository IDs.

## 13. Provider Data Handling

| Provider | Checked-in evidence | Provider documentation and remaining account evidence |
|---|---|---|
| OpenAI | Screened context goes to the global HTTPS Responses endpoint with `store: false`. | API inputs and outputs are excluded from training by default unless the customer opts in. Abuse monitoring is separate from Responses application state. Eligible projects can configure retention and regional processing. Confirm sharing, abuse-monitoring controls, contract, project, endpoint and model eligibility. [API data controls](https://developers.openai.com/api/docs/guides/your-data) |
| Neon | PostgreSQL URL comes from environment. The connector accepts URL options and does not enforce a specific TLS verification mode. | Neon documents TLS 1.2+, at-rest encryption, encrypted backups, regional selection and restore/branch history. Confirm the actual project, role, TLS peer verification, branches, region and restore window. [Security](https://neon.com/security) · [Regions](https://neon.com/docs/introduction/regions) · [Branching and restore](https://neon.com/docs/introduction/branching) |
| Render | Pages proxies to an HTTPS Render origin. No reviewed infrastructure file establishes deployed service regions or logging policy. | Render documents region selection, plan-based log retention, environment secrets and ephemeral filesystems by default. Confirm API/worker region, disk attachments, secret access, log access/retention and any log-stream destination. [Regions](https://render.com/docs/regions) · [Logs](https://render.com/docs/logging) · [Disks](https://render.com/docs/disks) · [Secrets](https://render.com/docs/configure-environment-variables) |
| Cloudflare | Same-origin Pages Function forwards API requests over HTTPS, strips cookie/host and prevents caching of API responses. | Cloudflare documents Pages regional processing on supported custom domains and metadata boundaries. Confirm eligibility, deployed domains, cache overrides, function logs and account data-localization configuration. [Pages localization](https://developers.cloudflare.com/data-localization/how-to/pages/) |
| Clerk | Server validates token signature, issuer, time and configured audience/authorized parties before synchronizing a local identity. | Clerk documents US hosting without region selection and single-user deletion through Dashboard or API. Confirm the specific instance, retention/export settings, deletion obligations and subprocessors. [Security](https://clerk.com/security) · [User management](https://clerk.com/docs/guides/users/managing) |
| GitHub | HTTPS calls, signed webhooks, live installation/user grants and scoped tokens guard private content. | GitHub documents installation token permission/repository scopes and separate Enterprise Cloud residency options. Confirm App registration permissions and the repository owner's plan, region and terms. [Installation tokens](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-an-installation-access-token-for-a-github-app) · [Enterprise Cloud residency](https://docs.github.com/enterprise-cloud@latest/admin/data-residency/about-storage-of-your-data-with-data-residency) |
| Redis | The broker and result backend use an environment-supplied `redis://` or `rediss://` URL. Celery messages carry review UUIDs and configured result expiry is one hour. | Hosting provider and plan are unverified. Redis supports TLS. Redis Cloud documents provider-specific persistence encryption and plan-dependent TLS. Confirm hosting provider, TLS verification, persistence, backup retention, access and region. [Redis TLS](https://redis.io/docs/latest/management/security/encryption/) · [Redis Cloud at rest](https://redis.io/docs/latest/operate/rc/security/encryption-at-rest/) |

## 14. Data Residency

ReviewPilot has no approved deployment-wide geographic policy. The OpenAI client uses the global endpoint. Cloudflare locality and the hosting regions for Render, Neon, Redis and external logging require account evidence. Clerk's documented US hosting and any GitHub repository-owner residency commitments need evaluation against the approved policy.

## 15. Encryption and Transport Security

GitHub and OpenAI clients and the Pages-to-Render proxy use HTTPS. Clerk signatures and trusted token claims are validated by the backend. GitHub OAuth credentials are encrypted before persistence. PostgreSQL and Redis runtime connection settings, certificate verification, key access, backup encryption, worker disks and hosted logging permissions require deployment evidence. Local disposable services establish behavior and migration compatibility only.

## 16. Sensitive Logging Verification

Audit producers pass controlled reason/outcome codes and typed UUIDs. Validation audit excludes paths, arguments, output and diagnostics. Retention logs batch counts and emits a fixed error when an operation fails. Existing redaction and response allowlists cover report persistence, API access and export. Synthetic secret checks exercise provider/validation diagnostics, request errors and audit fields. Hosted access logs, log streams, retention and redaction rules remain unverified.

## 17. Database and Migration Changes

Revision `0015` adds `retention_policies`, `security_audit_events`, audit indexes, a PR hold and a durable purge fence. It adds protection for security audit rows, gates disposition deletion, and blocks inserts that would recreate purged history. It removes review FKs from paid-attempt and delivery ledgers so those references can survive purging without changing quota or replay behavior. Existing application rows need no backfill. The PostgreSQL downgrade restores prior triggers and FKs only if audit, policy and fence/hold state is empty. Once governance history exists, leave the schema in place and prefer a forward fix.

## 18. API Changes

All routes are GET and return private, no-store responses for scoped reads.

| Path under `/api/governance` | Behavior |
|---|---|
| `/access` | Signed-in caller's local governance capability |
| `/repositories/{repository_id}/retention` | Current policy state and API process execution flag |
| `/repositories/{repository_id}/pull-requests/{number}/deletion-preview` | Counts, exclusions, actual or hypothetical eligibility |
| `/repositories/{repository_id}/audit-events` | Authorized audit page and optional scoped filters |

## 19. Frontend Governance Controls

Settings shows governance only for a caller with the server capability and a monitored repository. The panel shows policy status, preview counts and retained/external categories, and paged audit history. It uses labeled native inputs and buttons, semantic timestamps and announced status/errors. There is no destructive browser confirmation until authority and the intended workflow are approved.

## 20. Interaction with Existing Requirements

SEC-002 live grants remain the read and mutation boundary. SEC-003 screening and SEC-004 paid accounting are retained. REQ-004 and REQ-005 context/finding data are included in deletion. REQ-004A and REQ-007 share the admission fence with webhook intake and reconciliation. REQ-006 evidence follows the review and executor work requires external proof. REQ-008 retains an audit link when approved deletion removes the underlying decision. REQ-009 monitoring data remains outside a PR history purge.

## 21. Automated Test Results

| Requirement checks | Evidence |
|---|---|
| T001–T006 | Inventory test, policy revision and validation tests, repository scope and approval gates |
| T007–T016 | Scoped preview, PostgreSQL dependency cleanup and fence, audit-backed external attestation, synthetic failure and retry |
| T017–T022 | Age/effective-date checks, hold and batch limits, PostgreSQL concurrency and a five-state Beat configuration smoke test |
| T023–T032 | Signed permission replay, monitoring and decision events, safe tool metadata, governed cleanup, PostgreSQL append-only and concurrent writers |
| T033–T037 | Authenticated repository scope, role and revocation checks, filtered cursor pagination and local actor attribution |
| T038–T042 | Synthetic secret checks, safe failure diagnostics, export after purge, existing private-history authorization regression |
| T043–T048 | Frontend policy, preview, access and audit checks plus a Chrome keyboard smoke test. Destructive confirmation awaits an approved web workflow |
| T049–T058 | Full SEC and feature regression suites, disposable database migration and worker/service tests |

| Automated suite | Passed | Failed | Skipped | Blocked | Not run |
|---|---:|---:|---:|---:|---:|
| Backend, distinct cases across verified runs | 721 | 0 | 0 | 0 | 0 |
| Frontend component and proxy tests | 54 | 0 | 0 | 0 | 0 |
| Headless Chrome smoke with a synthetic API | 1 | 0 | 0 | 0 | 0 |

The final non-load backend run passed 714 cases, including 17 opt-in PostgreSQL cases. Six PostgreSQL/Redis/Celery service cases passed in the load-enabled rerun. The seventh, the 100-job worker-load case, passed in the preceding run and was omitted from the targeted rerun. The initial load-enabled run reported two fixture regressions, in the disposable delivery reset and the REQ-009 legacy fixture. The corrected tests passed on rerun. The focused audit API test passed after the final date-range validation adjustment. Frontend TypeScript and Vite build passed. Live hosted acceptance, external executor teardown and destructive browser confirmation were outside these automated counts and were not run.

## 22. Real-Service Verification

The disposable PostgreSQL schema tests cover the migration on synthetic legacy data, the guarded downgrade, server timestamps, scoped purge and artifact integrity, post-purge export denial, concurrent cleanup, rollback, restart/retry safety and append-only privileges. GitHub, OpenAI, Clerk and the validation executor are synthetic in these tests. The local PostgreSQL/Redis/Celery service tests also exercised webhook admission, paid claims, worker restart and broker outage. Three 500-delivery bursts produced 100 queued reviews apiece and webhook p95 latencies of 0.939, 0.917 and 0.904 seconds. All five deliberate broker-outage requests returned controlled 503 responses before successful replay. Production accounts and managed-service configurations were not accessed.

## 23. Known Limitations

The supported deletion unit is one logical PR and the fence prevents future reviews of that PR, including new snapshots. No selective review/version, repository-wide, personal-data, audit-retention or downloaded-export deletion is exposed. The application has no vendor-side cleanup or physical backup erasure mechanism. There is no runtime UI for policy publication, holds or cleanup attestation. Older security events are not reconstructed.

## 24. Residual Risks

Audit data and retained operational references can still be sensitive. Govern their access and eventual retention. Backup restores can reintroduce older application states and require reconciliation with deletion evidence before bringing a restored database online. A highly privileged database role can alter database controls. Review, scope and receipt policy decisions should consider restore behavior and long-lived metadata.

## 25. Deployment Prerequisites

Apply `0015` before a coordinated API/worker rollout in an approved environment. Use separate schema owner and restricted runtime roles. Validate hosted TLS, policy authority, backups, logs, regions and recovery evidence. Begin with the execution flag off, then validate the preview path and operator access in staging. The [governance policy](../security/REQ-010-data-governance-policy.md) describes publication, holds and cleanup evidence.

## 26. Acceptance Criteria

| Area | Evidence and status |
|---|---|
| Inventory and mechanism | Inventory, revision validation, prospective scoping, preview and local verification |
| Authorized deletion and dependencies | Automated system path, explicit approval gate, scoped PostgreSQL integration tests |
| Audit recording, immutability and authorization | Scoped API, PostgreSQL triggers and restricted-role tests, linked disposition and signed replay checks |
| Provider retention, encryption, residency and logging | Checked-in settings and public provider evidence reviewed. Hosted account confirmation is outstanding |
| Web deletion approval and browser end-to-end | Awaiting destructive authority. Component tests and a headless Chrome smoke test exercise the authorized preview and history UI |
| Production rollout | Awaiting approvals and deployment evidence |

## 27. Modified Files

- Persistence and configuration in `backend/alembic/versions/0015_governance.py`, `backend/app/models/`, `backend/.env.example` and `backend/app/celery_app.py`.
- Governance and event producers in `backend/app/governance/`, `backend/app/main.py`, and the GitHub, webhook, repository, review and validation modules.
- Settings in `frontend/src/Governance.tsx` and `frontend/src/App.tsx`.
- Governance, migration, webhook and validation tests in `backend/tests/` and `frontend/tests/governance.test.mjs`.
- This report and the governance policy in `docs/security/`.

## 28. Recommended Next Task

REQ-011 — Deliver Reports and Failure Notifications. REQ-010 approvals and production verification can proceed independently of that requirement.
