# SEC-002 implementation report

## 1. Summary

Repository discovery, monitored metadata and stored reviews now require current GitHub user access through the relevant GitHub App installation. A local disconnect clears the encrypted credential and disables that user's selections. Signed GitHub installation events restrict affected access, and the worker rechecks before retrieving a diff, before sending it to the provider, and before saving results. Historical repository and review rows are retained.

The controls passed offline regression tests. PostgreSQL lock behavior under real worker and API contention remains unverified in this environment.

## 2. Root cause

Before SEC-002, `GET /api/repositories/monitored` and `GET /api/reviews` accepted an active `MonitoredRepository` row as sufficient evidence to disclose data. Both queries filtered by local user ID, but neither checked the associated connection or the caller's current GitHub access. Disconnect and installation changes could leave a selection active. Webhook intake handled pull request events, and the worker chose a matching connected subscriber and used an installation token for retrieval. That token established the app's access independently of the subscriber's GitHub permissions.

Clerk JWT validation maps the verified issuer and subject to a local `User`. A `GitHubConnection` belongs to that user and stores the verified GitHub account and installation IDs. Installations can belong to personal accounts or organizations. The existing callback checks the personal account owner or an active organization admin. The earlier callback discarded the user token after that verification.

Monitoring is per user and bound to a specific connection. `Repository` is shared by stable GitHub repository ID and stores the repository name, URL, and visibility flag. Reviews are shared through `Review → PullRequest → Repository`. Findings belong to a review. Multiple users can monitor the same repository through independent connections. The inbox is the only implemented review retrieval endpoint and includes status, summary, findings, and PR metadata. Review detail and export routes are absent.

## 3. Security design

- **Current proof.** A live App-authenticated installation lookup confirms the installation belongs to the app and is available. A GitHub App user token then queries the installation's user-scoped repository list. Reads and monitoring changes intersect the result with stable repository IDs and, for saved data, with the Clerk user's active selection bound to that exact connection. The check applies to public and private repositories because a saved visibility flag can lag a change on GitHub. [GitHub installation REST endpoints](https://docs.github.com/en/rest/apps/installations#list-repositories-accessible-to-the-user-access-token)
- **Failure behavior.** Missing or invalid Clerk credentials yield 401. A confirmed GitHub denial filters the repository from protected lists, and explicit inaccessible selections yield 403. A deleted or inaccessible installation can yield 404 on an explicit connection operation. Temporary or invalid upstream authorization responses yield a sanitized 503 on protected read paths. The review query receives authorized IDs before ordering and applying its limit. Protected responses are marked `no-store`.
- **Credentials and disconnect.** The callback encrypts the GitHub access token and any refresh token with a dedicated Fernet key. Token rotation is serialized on the connection row. Local disconnect clears credentials and deactivates that user's selections in the same transaction. Switching installations also deactivates selections from the previous installation. Peers retain their own selections and still prove their own access. [GitHub user-token rotation](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/refreshing-user-access-tokens)
- **Webhook revocation.** The existing HMAC verification gates installation deletion, suspension, resumption, and repository removal and addition events. Deletion clears credentials and leaves a durable deletion record. Suspension restricts affected connections, and resumption still requires live installation and user checks. Removed repository IDs are blocked per installation and their selections deactivated. Addition lifts the block for live discovery and explicit reselection. Receipts deduplicate redelivery, and each receipt commits with its state changes. GitHub can omit specific removed IDs when switching from all repositories to selected repositories. Live user checks cover that case. [GitHub webhook payloads](https://docs.github.com/en/webhooks/webhook-events-and-payloads#installation_repositories)
- **Background processing.** Intake requires an active selection bound to a connected local credential. After claiming the job, the worker verifies a current subscriber grant and uses the GitHub user token for the PR and comparison requests. It rechecks the same connection and installation before AI transfer and before persistence. Each recheck reloads connection and selection state. Revocation uses the existing Failed lifecycle and controlled authorization error. The final check holds the connection lock through result persistence. No GitHub or AI payload appears in authorization errors. [GitHub pull request API](https://docs.github.com/en/rest/pulls/pulls#get-a-pull-request), [GitHub comparison API](https://docs.github.com/en/rest/commits/commits#compare-two-commits)
- **Frontend.** Requests bypass the browser cache. The workspace clears data after disconnect and clears stale repository and inbox data when authorization fails. A change of signed-in user remounts the workspace.

## 4. Modified files

| Files | Purpose |
| --- | --- |
| `backend/app/github/access.py`, `backend/app/github/routes.py`, `backend/app/github/service.py` | Shared live authorization, connection lifecycle, encrypted OAuth credentials, user-scoped GitHub requests |
| `backend/app/repositories/routes.py`, `backend/app/reviews/routes.py` | Apply authorization before returning saved metadata or querying review history |
| `backend/app/reviews/service.py` | Recheck worker authorization at retrieval, transfer, and persistence boundaries |
| `backend/app/webhooks/routes.py`, `backend/app/webhooks/schemas.py`, `backend/app/webhooks/service.py` | Verify existing HMAC path, process installation events, record revocations, restrict PR intake |
| `backend/app/config.py`, `backend/app/database.py`, `backend/.env.example` | Read the dedicated encryption key and hide SQL parameters in exceptions |
| `backend/app/models/identity.py`, `backend/app/models/__init__.py`, `backend/alembic/versions/0007_github_user_credentials.py` | Add encrypted credential storage, delivery receipts, and installation/repository removal records |
| `backend/tests/test_sec002.py`, `backend/tests/test_github.py`, `backend/tests/test_github_webhooks.py`, `backend/tests/test_monitored_repositories.py`, `backend/tests/test_models.py`, `backend/tests/test_review_processing.py`, `backend/tests/test_stage2_integration.py`, `backend/tests/performance/{bootstrap,test_performance}.py` | Regression coverage and synthetic authorization fixtures for affected existing tests |
| `frontend/src/App.tsx`, `frontend/tests/repository-states.test.mjs` | Remove stale protected data from view and verify failure handling |

## 5. Database changes

Alembic revision `0007` adds a nullable encrypted credential field to `github_connections` and creates the installation delivery and removed repository tables. Existing users, selections, repositories, and reviews are preserved. Existing connections have no encrypted credential and must go through the GitHub connection flow again. The downgrade removes the new field and tables, including their authorization state. The automated migration test generated both PostgreSQL upgrade and downgrade SQL offline.

For a rollout, the API and worker need the same dedicated `GITHUB_USER_TOKEN_KEY` from the environment's secret store, existing GitHub App credentials, and revision `0007`. Apply the schema and roll out the API and worker together before reconnecting users. GitHub must deliver installation lifecycle and repository selection events to the existing signed route. No production migration or configuration change was made.

## 6. Regression test results

| Test ID | Scenario | Result |
| --- | --- | --- |
| SEC-002-T001 | Current GitHub user access permits private metadata and review reads | Passed |
| SEC-002-T002 | Disconnect disables discovery and protected reads while retaining history | Passed |
| SEC-002-T003 | Signed deletion restricts only the affected installation and blocks stale reconnect | Passed |
| SEC-002-T004 | Signed repository removal excludes that repository from discovery, totals, monitoring, and reviews | Passed |
| SEC-002-T005 | Loss of GitHub user permission with an active installation hides protected data | Passed |
| SEC-002-T006 | A known review ID cannot bypass the caller's scope | Passed |
| SEC-002-T007 | A peer's independent authorization survives the other user's disconnect | Passed |
| SEC-002-T008 | A revoked queued review fetches no diff and makes no AI call | Passed |
| SEC-002-T009 | Upstream authorization outage returns 503 without protected content | Passed |
| SEC-002-T010 | Duplicate deletion leaves authorization revoked | Passed |
| SEC-002-T011 | Revoked history is filtered before applying the review limit | Passed |
| SEC-002-T012 | Independent-session revocation before AI and before persistence prevents further protected processing | Passed |
| PostgreSQL/Redis workloads | Real-process workload and lock behavior under contention | Blocked |

Backend command `REVIEWPILOT_PERFORMANCE=1 .venv/bin/python -m pytest -q -ra` passed 327 tests, including the auth, GitHub, webhook, repository, inbox, worker, and migration SQL suites. Two workloads skipped because dedicated loopback PostgreSQL/Redis were unavailable. The frontend passed all 30 tests and its TypeScript/Vite production build.

## 7. Security considerations

- Authorization depends on the GitHub permission view at the time of each check. GitHub state propagation and in-flight operations create a short check-to-use window. The worker can discard results after a revoked transfer, but it cannot recall an HTTP request the provider has already received. A browser can retain information the user previously saw. The inbox revalidates at its next poll, and repository screens clear stale data on refresh or a failed authorization request.
- Local row locks serialize credential rotation and known revocations under PostgreSQL. Revocation commits between worker stages were exercised using independent SQLite sessions. SQLite cannot verify PostgreSQL row-lock semantics.
- A late signed removal can conservatively hide a repository until a corresponding addition is delivered. A late suspension can require a current unsuspend event. Fresh GitHub checks remain mandatory for access after either positive event. A discovery request with outstanding removals may read several GitHub pages to compute a filtered count.
- GitHub refresh rotation and the database write span two systems. A lost refresh response or a database failure after GitHub consumes the old token can require reconnection. Keep the encryption key separate from database backups and available to both application processes.
- Worker retrieval requires the existing GitHub App repository permissions for pull requests and contents in the user context. Production GitHub installation configuration and live account behavior were outside the offline verification.

## 8. Acceptance criteria

| Criterion | Verification |
| --- | --- |
| Server-side private repository and review authorization, including user permission loss | Passed in offline API tests |
| Disconnect, installation deletion, repository removal, and duplicate delivery | Passed in signed webhook and API tests |
| Independent shared access, review ID isolation, and filtering before pagination | Passed in offline API tests |
| Pending and in-flight worker checks, including fail-closed dependency handling | Passed in mocked worker and API tests |
| Supported workflows and frontend state | Offline backend suite and frontend tests/build passed; rollout requires migration, key configuration, and reconnection |
| PostgreSQL concurrency under real workload and live GitHub integration | Unverified; dedicated local services unavailable and production testing outside scope |
| Regression tests added and scope limited to SEC-F001 | Verified by change review |

**SEC-F001 status** Partially Resolved pending verification of PostgreSQL concurrency and the deployed GitHub integration.

## 9. Recommended next task

SEC-003 is the next planned task.
