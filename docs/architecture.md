# ReviewPilot System Architecture

## Architecture overview

ReviewPilot is a React/TypeScript application backed by FastAPI, PostgreSQL,
and Redis-backed Celery workers. Clerk manages user sessions. The backend
verifies Clerk session tokens, synchronizes local users, connects GitHub App
installations, lists accessible repositories, and persists monitoring selections.
Signed GitHub pull-request webhooks create durable review records and dispatch
background tasks after the database transaction commits.

**The background-job lifecycle is implemented; code analysis is not yet
implemented.** The worker currently runs an empty processing function and marks
the review Completed without producing findings. AI/LLM integration, repository
retrieval/RAG, validation, notifications, and review-result delivery remain future
work. This document reflects source code and checked-in configuration inspected
on October 9, 2026; it does not confirm that external services are running.

## Architecture diagram

Solid arrows show implemented interactions when the services are configured and
running. Blue nodes represent implemented components, amber represents an
implemented placeholder, and gray dashed nodes/arrows represent future work.
Monitoring endpoints are implemented but currently have no frontend caller.

```mermaid
flowchart LR
    user["User"]
    frontend["Frontend: React + TypeScript + Vite<br/>frontend/src/main.tsx and App.tsx<br/>Sign-in, GitHub connection, repository browsing"]
    clerk["Clerk<br/>Session JWTs, JWKS, Backend API"]
    proxy["API proxy: /api/*<br/>Production: frontend/vercel.json (Vercel)<br/>Development: vite.config.ts"]

    subgraph backend["FastAPI backend — backend/app/main.py (Render target)"]
        direction TB
        auth["Authentication dependency<br/>auth/dependencies.py: get_current_user<br/>auth/providers.py: ClerkProvider"]
        githubRoutes["GitHub routes + GitHubService<br/>github/routes.py and service.py<br/>/api/github/*"]
        monitoring["Monitoring routes<br/>repositories/routes.py<br/>GET / PUT /api/repositories/monitored<br/>Backend only; no current UI caller"]
        webhook["Webhook ingestion + dispatch<br/>webhooks/routes.py and service.py<br/>POST /api/webhooks/github<br/>HMAC verification and deduplication"]
    end

    github["GitHub App + GitHub REST API<br/>Installation / OAuth authorization<br/>GitHub repositories and pull requests"]
    database[("PostgreSQL / Neon-compatible<br/>database.py: SQLAlchemy + Psycopg 3<br/>Users, connections, monitoring, PRs, reviews<br/>Alembic migrations 0001–0005")]
    redis[("Redis<br/>REDIS_URL<br/>Celery broker + task result backend")]
    worker["Celery worker<br/>celery_app.py + reviews/tasks.py<br/>review_pull_request(review_id)<br/>Queued → Running → Completed / Failed"]
    placeholder["reviews/service.py<br/>process_pull_request_review<br/>Implemented no-op: no findings"]
    future["Planned / Not Yet Implemented<br/>PR code/diff retrieval, AI/LLM review, RAG<br/>Validation, notifications, review-results API/UI"]

    user -->|"1. Open app / sign in"| frontend
    frontend <-->|"Clerk widgets and session getToken()"| clerk
    frontend -->|"2. Authorization: Bearer JWT"| proxy
    proxy -->|"3. Protected API requests"| auth
    auth <-->|"JWKS; verified-email lookup when needed"| clerk
    auth <-->|"Create / synchronize local user"| database
    auth -->|"Verified local User"| githubRoutes
    auth -->|"Verified local User"| monitoring
    frontend -->|"4. Redirect to install App and authorize"| github
    github -->|"Browser redirect to /github/callback"| frontend
    githubRoutes <-->|"5. OAuth ownership check, App JWT,<br/>installation token, repository metadata"| github
    githubRoutes <-->|"Callback state and connection metadata"| database
    monitoring -->|"Verify access via GitHubService"| github
    monitoring <-->|"Repository metadata and monitoring selections"| database
    githubRoutes -->|"JSON through API proxy:<br/>connection health / repository list"| frontend
    github -->|"6. Signed pull_request events:<br/>opened, synchronize, reopened"| webhook
    webhook <-->|"7. Check monitoring; upsert PR;<br/>commit Queued review with commit SHA"| database
    webhook -->|"8. After commit: delay(review_id)"| redis
    redis -->|"9. Deliver task"| worker
    worker <-->|"Claim review; persist status,<br/>timestamps and safe failure message"| database
    worker -->|"Call processing boundary"| placeholder
    worker -->|"Task execution result; expires in 1 hour"| redis
    placeholder -.->|"Future implementation only"| future

    classDef implemented fill:#eaf2ff,stroke:#4169a1,color:#172b4d;
    classDef placeholderStyle fill:#fff3d6,stroke:#b7791f,color:#573b12;
    classDef planned fill:#f1f1f1,stroke:#777,color:#333,stroke-dasharray:5 5;
    class frontend,clerk,proxy,auth,githubRoutes,monitoring,webhook,github,database,redis,worker implemented;
    class placeholder placeholderStyle;
    class future planned;
```

## Major components and data flows

### Frontend and API routing

[frontend/src/main.tsx](../frontend/src/main.tsx) wraps the application in
`ClerkProvider` and `BrowserRouter`.
[frontend/src/App.tsx](../frontend/src/App.tsx) implements `/sign-in`, `/sign-up`,
the protected workspace `/`, and the protected browser callback
`/github/callback`. Its `githubRequest()` helper obtains a session token with
`getToken()` and sends Bearer-authenticated requests to `/api/github/*`.
The workspace displays connection health and paginated accessible repositories.

In production, [frontend/vercel.json](../frontend/vercel.json) rewrites `/api/*`
to `https://reviewpilot-u1oa.onrender.com/api/*` and provides the SPA fallback.
Locally, [frontend/vite.config.ts](../frontend/vite.config.ts) proxies `/api` to
`VITE_API_PROXY_TARGET`, defaulting to `http://localhost:8000`.

### FastAPI routes and Clerk authentication

[backend/app/main.py](../backend/app/main.py) registers these application routes:

| Endpoint | Current behavior | Authentication |
| --- | --- | --- |
| `GET /health` | Public liveness response; does not check the database or Redis | None |
| `POST /api/github/authorization` | Return GitHub installation/OAuth URLs and persist a ten-minute hashed state nonce | Clerk Bearer token |
| `POST /api/github/callback` | Consume user-bound state, verify GitHub identity/installation ownership, save connection | Clerk Bearer token |
| `GET /api/github/connection` | Return persisted connection metadata and live installation health | Clerk Bearer token |
| `DELETE /api/github/connection` | Deactivate local connections and clear pending state; does not uninstall the App | Clerk Bearer token |
| `GET /api/github/repositories` | List repositories accessible through the installation, with pagination | Clerk Bearer token |
| `GET /api/repositories/monitored` | Read the user's persisted active monitoring selections | Clerk Bearer token |
| `PUT /api/repositories/monitored` | Verify GitHub access and replace the user's nonempty selection | Clerk Bearer token |
| `POST /api/webhooks/github` | Ingest supported PR events and publish review tasks | GitHub HMAC signature; no Clerk token |

[auth/providers.py](../backend/app/auth/providers.py) verifies RS256 Clerk JWTs
using the configured issuer's cached JWKS, checking required claims, expiry,
issuer, and configured authorized parties/audience. Default session tokens
require a verified primary-email lookup through Clerk's Backend API; signed
custom verified-email claims can avoid that lookup.
[auth/dependencies.py](../backend/app/auth/dependencies.py) then creates or
synchronizes the PostgreSQL `User` by issuer/subject before a protected handler
runs. An alternative OIDC UserInfo adapter also exists, but the frontend uses Clerk.

### GitHub App connection and repository access

[github/routes.py](../backend/app/github/routes.py) manages user-scoped connections
and callback state. The frontend retains state and installation information in
tab `sessionStorage`, redirects to installation and then OAuth authorization,
and forwards the callback as an authenticated JSON POST. The backend stores only
the state hash/expiry, consumes it before external calls, exchanges the OAuth
code, and verifies personal-account ownership or active organization-admin access.

[github/service.py](../backend/app/github/service.py) signs short-lived App JWTs,
checks installations, mints installation access tokens, and fetches repository
metadata from `/installation/repositories`. GitHub tokens remain in request
memory and are never persisted. **There is no implemented GitHub PR listing,
diff retrieval, repository cloning, or review-comment publication.** PR metadata
currently enters the system through webhooks.

### PostgreSQL data model

[database.py](../backend/app/database.py) supplies SQLAlchemy sessions and a
PostgreSQL engine using Psycopg 3 and `DATABASE_URL`. Neon is mentioned in
[backend/README.md](../backend/README.md); the code supports PostgreSQL generally
and does not establish a particular live Neon deployment. Alembic migrations
in [backend/alembic/versions](../backend/alembic/versions) define eleven application
tables, including both active workflow data and future feature schemas:

| Model group | Tables and relationships | Runtime use |
| --- | --- | --- |
| Identity | `users` → `github_connections`; `github_authorization_states` belongs to a user | Authentication and GitHub connection flow |
| Monitoring | `monitored_repositories` links users, repositories, and optionally connections | Persisted selections and webhook eligibility |
| Reviews | `repositories` → `pull_requests` → `reviews`; each review snapshots a commit SHA | Webhook ingestion and worker lifecycle |
| Findings and validation | `reviews` → `review_findings` / `validation_results` | Schema exists; processing does not populate it |
| Repository context | `repository_chunks` belongs to a repository and commit | Schema exists; no indexing or retrieval pipeline |
| Notifications | `email_notifications` links reviews and optional users | Schema exists; no delivery service |

The model definitions are in [backend/app/models](../backend/app/models).
`RepositoryChunk.embedding` is a nullable numeric JSONB array, with optional
`embedding_model` metadata. It is **not** a pgvector column; no vector extension,
embedding generation, similarity search, or RAG runtime is implemented.

### Webhooks, Redis, and Celery review processing

[webhooks/routes.py](../backend/app/webhooks/routes.py) verifies
`X-Hub-Signature-256` against the raw request body using `GITHUB_WEBHOOK_SECRET`.
Only `pull_request` events with `opened`, `synchronize`, or `reopened` actions are
processed. [webhooks/service.py](../backend/app/webhooks/service.py) requires an
existing repository with at least one active monitoring selection, updates its
PR metadata, and stages a Queued review through
[reviews/queue.py](../backend/app/reviews/queue.py). Multiple users monitoring
the same repository share one webhook review for a PR commit.

After commit, the webhook calls `review_pull_request.delay(review_id)` and
returns HTTP 202 with the review ID. Delivery IDs and PR/commit database
constraints prevent duplicate webhook reviews. A publish failure returns 503
while retaining the Queued row; webhook redelivery can republish it.

[celery_app.py](../backend/app/celery_app.py) uses the same `REDIS_URL` for the
broker and result backend, with JSON serialization and one-hour task-result
expiry. [reviews/tasks.py](../backend/app/reviews/tasks.py) atomically claims a
Queued review, commits Running, calls `process_pull_request_review()`, and
persists Completed or Failed plus timestamps. Duplicate tasks cannot claim
non-Queued reviews. PostgreSQL holds application review state; Redis holds
messages and Celery execution results. The task returns no review report.

[reviews/service.py](../backend/app/reviews/service.py) contains only the
processing placeholder. **Completed currently means that this no-op function
returned successfully, not that the PR was analyzed.** Status is stored in the
database, but no current route or frontend screen exposes reviews or findings.
There is no automatic retry, transactional outbox, or recovery for stranded
Queued/Running rows.

### Deployment evidence

Vercel routing and the Render backend target are checked in. The backend README
describes a separate Render background worker and a Redis service named
`reviewpilot-redis`, sharing `DATABASE_URL` and `REDIS_URL` with the API. Its worker
command is `celery -A app.celery_app:celery_app worker --loglevel=info`, run from
`backend/`. These are deployment instructions, not proof of provisioned services.

[docker-compose.yml](../docker-compose.yml) contains `services: {}`;
`.github/workflows/` contains only `.gitkeep`. There are no implemented Compose
services, CI workflows, or checked-in Render provisioning manifests.
The root README still describes the initial scaffold; the application source,
migrations, and service configuration provide the current architecture evidence.

## Implemented vs Planned

| Area | Implemented now | Planned / Not Yet Implemented |
| --- | --- | --- |
| Frontend | Clerk auth, protected workspace, GitHub callback, connect/disconnect, repository browsing | Monitoring-selection UI; PR/review/findings screens |
| Authentication | Clerk JWT verification and local user synchronization; alternative OIDC adapter | No additional provider integration beyond these adapters |
| GitHub App | Installation/OAuth flow, ownership checks, connection health, installation-token repository listing | PR/code/diff retrieval; publishing review results to GitHub |
| Monitoring and webhooks | Authenticated monitoring API; signed PR ingestion; persisted PRs and deduplicated Queued reviews | Frontend integration for monitoring selections; other webhook event/action handling |
| Background processing | Redis/Celery configuration, post-commit dispatch, atomic claims, status/timestamp/failure persistence | Actual code review; automatic retry/crash recovery and transactional outbox |
| AI/LLM | Worker processing boundary exists | LLM client/provider, prompts, analysis, summaries, generated findings |
| Repository context / RAG | `RepositoryChunk` model/migration with text and nullable JSONB embedding fields | Repository ingestion, chunking, embeddings, vector storage/search, context retrieval |
| Validation and notifications | `ReviewFinding`, `ValidationResult`, and `EmailNotification` models/migrations | Finding production, test/lint/security execution, email delivery |
| Result delivery | Connection/repository JSON reaches frontend; review lifecycle stored in PostgreSQL | Review-results API, polling/push updates, report display |
| Deployment | Vercel rewrites to a named Render backend; documented worker/Redis setup; PostgreSQL support | Compose service definitions, CI automation, provisioning manifests; live service status unverified |

Existing backend tests cover authentication, GitHub connections, monitoring,
webhook ingestion, database constraints/migrations, and Celery lifecycle;
frontend tests exercise the GitHub callback. They use isolated databases and
mocked external boundaries, so their presence does not establish a live
GitHub/Neon/Redis deployment or an implemented AI review pipeline.
