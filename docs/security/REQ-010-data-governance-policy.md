# REQ-010 data governance policy

## Inventory and classification

The inventory describes checked-in source and schema. Production contents, account settings, backup copies and hosted logs require operator evidence.

| Category and sensitivity | Storage and scope | Access, dependencies and logging exposure | Retention and providers |
|---|---|---|---|
| Identity and credentials, restricted | PostgreSQL users, GitHub connections and authorization states. Clerk identity and GitHub installation/account data. | User-scoped auth and connection operations. GitHub OAuth credentials are encrypted and cleared on disconnect. App/installation tokens are transient. Disconnect deactivates selections. Local IDs and controlled outcomes can appear in logs. | Callback state expires logically. Identity retention and personal-data deletion await approval. Clerk and GitHub account policies are unverified. |
| Repository and PR metadata, confidential | PostgreSQL repositories, user monitoring subscriptions and branch/language rules, pull requests, GitHub installation and repository receipts. | Live GitHub grants protect private history. Names, paths, rules, branches, titles and commit SHAs can disclose private activity. Operational logs can carry opaque IDs. | Monitoring and PR source metadata are outside review-history purge. Repository metadata retention awaits approval. GitHub source lifecycle and Neon backup/restore are external. |
| AI reviews and human decisions, restricted | PostgreSQL versions, attempts, findings, decision history, summaries, evidence, impact, model/provenance and retry links. | Live GitHub grants for reads and JSON exports. Finding decisions are attributed and can contain rationale. Exports are generated per request. Logs use attempt IDs, outcomes and controlled provider diagnostics. | Eligible application records follow an approved review-history policy. OpenAI project retention, Neon backups and client-downloaded copies require separate evidence. |
| Repository context, restricted | In-memory diffs/excerpts and GitHub snapshot blobs. Context provenance is embedded in reviews. The schema also contains repository chunks scoped to repository/commit. | GitHub grants and secret screening constrain retrieval and OpenAI transmission. Review purge removes embedded provenance. Shared chunk storage has no attributable review FK. | In-memory data follows process lifetime. Embedded provenance follows review history. Shared chunks, OpenAI copies and host diagnostics require separate scope and verification. |
| Validation, restricted | Embedded report and tool evidence, validation result rows, transient snapshot/job/reply and potentially an isolated executor. | Normalized evidence follows review authorization. Audit records tool IDs and controlled outcomes. Executor persistence and teardown require evidence before purging affected history. | Persisted evidence follows review history. The checked-in executor admission returns unavailable. External execution is tested with synthetic replies. |
| Operational metadata, confidential | PostgreSQL paid-attempt and delivery ledgers, review retry/dead-letter fields, reconciliation checkpoints and notification bookkeeping. Redis/Celery messages and results. | Queue messages carry review UUIDs. Retry/dead-letter details and notification bookkeeping follow the review. Paid attempts and delivery receipts preserve cost and replay controls. Worker and platform logs can contain identifiers. | Celery result expiration is one hour in application config. Broker persistence, operational identifiers, checkpoints, Render logs and backups require approved retention. Purged delivery IDs are hashed. |
| Audit metadata, confidential | PostgreSQL security events scoped by repository, installation or actor. | Privileged reads require current GitHub access for repository scope. Events contain controlled codes and opaque references, including links to original disposition events. | The ledger survives application review deletion. Audit-specific lifetime, independently protected copies and Neon backup retention await approval. |

## Approved policies

No organizational approvals were supplied. There is no default retention duration. Approval is required for the retention start and duration, deletion scope and authority, past data, holds, audit survival and retention, operational identifiers, exports, backup expiry, provider data handling and geographic requirements.

## Proposed technical controls

The supported purge unit is all ReviewPilot review history for one logical PR. This keeps versions, retry lineage, findings, evidence and decision rationale in one unit. PR metadata, a durable admission fence, opaque paid-attempt/delivery references and security audit metadata are outside the purge. A fenced PR cannot admit more reviews. Verify that this scope and ongoing admission behavior meet the approved policy before enabling execution.

A repository-specific policy is prospective from its effective timestamp. Each attempt in the PR must have been created on or after that timestamp and reached the configured age. A draft or inactive replacement stops enforcement. A retention hold excludes a PR. Automated execution is off by default. Privileged web users may inspect policy, audit and preview; publication and execution are operator/system responsibilities. No policy row is seeded by the migration.

## Provider evidence

See the [implementation report](../requirements/REQ-010-implementation-report.md) for checked-in settings, provider documentation, and account evidence still required.

## Operator controls

Use the deployment's trusted operator environment and its audited DB credentials for policy changes. Operator identity is an existing, verified local Admin UUID. Repository and PR scope use ReviewPilot internal UUIDs.

1. Record organizational approval in the organization's change system and establish the approved repository, effective time, age, deletion scope and exclusions.
2. Call `publish_policy` in `app.governance.retention` with `PolicyRevision` using the approved values. Commit a draft, then a matching approval, then a matching activation when authorized. Each call adds a new revision and audit event. A new draft can pause the current policy.
3. Use `set_retention_hold` to place or release a PR hold in the same transaction as the audit event. Hold decisions and authority come from the approved policy.
4. Use Settings or `REVIEW_RETENTION_MODE=preview` for dry-run verification. The scan reports up to the bounded batch size. Setting the worker and Beat to `execute` requires explicit authorization. Keep the API, worker and Beat settings consistent for accurate display. The Settings panel reports the API process setting. Setting either service to `off` prevents scheduled execution from that service.
5. For an executor-managed artifact, first independently verify successful cleanup and collect an evidence reference outside ReviewPilot. Then use `attest_external_cleanup` with that opaque evidence UUID. Call it again only when later tool activity requires a fresh verification. No provider files are removed by this function.
6. On restore, reconcile restored records and fences against independently retained deletion evidence before releasing job processing and review access. Confirm provider log, snapshot and backup expiry separately.

Recommended privilege split for deployment uses schema ownership for migrations, SELECT/INSERT on the audit table for trusted runtime event producers, and SELECT on retention policies for the API and worker. The trusted policy publisher needs INSERT on retention policies. Audit runtime roles need no audit UPDATE, DELETE, TRUNCATE or DDL privileges. Restrict deletion and fence-writing privileges to the workload approved to run retention wherever deployment supports separated database credentials.
