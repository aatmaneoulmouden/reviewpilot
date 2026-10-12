# ReviewPilot system architecture

ReviewPilot uses React/TypeScript, FastAPI, SQLAlchemy/PostgreSQL, Redis-backed
Celery, Clerk authentication and a GitHub App. The local review implementation
now retrieves pinned PR diffs and generates validated OpenAI review reports.
This describes source behavior; the deployed workflow has not been verified.

```mermaid
flowchart LR
    user[User] --> frontend[React inbox and monitoring]
    frontend --> auth[FastAPI and Clerk authentication]
    auth --> github[GitHub App connection and repositories]
    auth --> results[User-scoped persisted review reports]
    github <--> gh[GitHub REST API]
    gh --> webhook[Signed PR webhook]
    webhook --> db[(PostgreSQL)]
    webhook --> redis[(Redis / Celery)]
    redis --> worker[Atomic review claim]
    worker --> processor[Pinned diff retrieval and validation]
    processor <--> gh
    processor --> ai[OpenAI Responses structured output]
    ai --> processor
    processor --> worker
    worker --> db
    db --> results
    results --> frontend
```

## Authentication and GitHub access

`auth/providers.py` verifies Clerk JWTs against issuer/JWKS and configured
parties/audience. `auth/dependencies.py` synchronizes local users. An OIDC
alternative exists; the frontend uses Clerk.

GitHub connection routes persist short-lived hashed callback state, verify OAuth
identity and installation ownership or organization-admin access, and store
connection metadata without tokens. `github/service.py` uses App JWTs and
installation access tokens. Repository monitoring verifies GitHub access and
stores user/repository subscriptions bound to connections. Tokens stay in memory.

The processor selects a connected installation through an active, matching-user
monitoring subscription. GitHub authorizes each PR/comparison request. It checks
repository identity, exact immutable head SHA, and stable base/head metadata.
It fails stale snapshots rather than analyzing a newer PR head.

## Review data and worker lifecycle

Models define users, connections, authorization states, repositories, monitoring
subscriptions, PRs, reviews, findings, validation results, chunks and notifications.
Alembic migrations `0001`–`0006` manage schema. `0006` adds nullable review analysis
provenance and controlled error codes; it leaves historical data unchanged.

Signed `opened`, `synchronize` and `reopened` webhooks upsert PR metadata and
commit Queued rows with immutable commit SHAs. Unique delivery and PR/commit
constraints deduplicate webhook runs. Celery dispatch happens after database
commit. Shared repository subscriptions share review runs.

A conditional write claims only Queued rows and commits Running. The processing
boundary retrieves complete bounded diff context, calls OpenAI, and validates
structured content, commit identity and finding locations. The task requires an
explicit outcome, then flushes summary/findings/provenance and commits Completed
atomically. A real zero-findings analysis is valid. Failure rolls back partial
writes and records a controlled error; database outages can leave a row Running.
Duplicate task delivery cannot claim Running, Completed or Failed rows.

`GET /api/reviews` authenticates the caller and scopes reports to their active
repository subscriptions. It returns commit identity, verified analysis flag,
summary/findings and controlled error messages. The inbox polls every 15 seconds
and distinguishes Queued, Running, confirmed Completed with findings, confirmed
Completed without findings, Failed, and historical/unverified completions.
Provenance-free legacy Completed records never imply “no issues found.”

## Implemented scope and remaining capabilities

Actual analysis covers complete text diffs within the configured fixed limits.
No RAG, vector search, repository ingestion, test/lint execution, notifications,
GitHub publication, automatic recovery/retries, or transactional outbox exists.
`RepositoryChunk`, `ValidationResult` and notification schemas do not establish
implemented runtimes. Finding validation checks structure and locations; humans
still assess semantic correctness. Unsupported/partial contexts fail explicitly.

The existing deployment setup uses Vercel API rewrites, a Render FastAPI target
and a separate Celery worker sharing DATABASE_URL and REDIS_URL. These checked-in
instructions do not prove service health. OpenAI and GitHub credentials are
required on the updated worker. Migration and coordinated API/worker/frontend
rollout require approval and subsequent end-to-end verification.

See [review processing and rollout notes](review-processing.md) for the precise
contract, fixed limits, historical audit, configuration and deployment steps.
