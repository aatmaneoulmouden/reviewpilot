# ReviewPilot — Project Implementation and Status Report

University group project · Management Information Systems  
Assessment date: November 14, 2026 · Repository base: `53a4380` plus existing working-tree changes

## 1. Executive Summary

ReviewPilot is an advisory GitHub pull-request review application for repository owners, developers, team leads, and reviewers. The project addresses the effort and inconsistency involved in reviewing changes across repositories, including changes submitted by AI coding agents. It automates the first pass by gathering a commit-specific diff and optional repository context, obtaining structured candidate findings from an AI model, and presenting results for human review.

The application uses React, TypeScript, Vite, Clerk, FastAPI, PostgreSQL, SQLAlchemy, Alembic, Celery, Redis, a GitHub App, and the OpenAI Responses API. The current tree implements signed webhook ingestion, subscription-based monitoring, bounded context retrieval, structured findings, recovery and manual retry, review history and human dispositions, governance controls, and an email outbox. Local automated tests and disposable infrastructure runs support much of this implementation. Earlier hosted testing observed Cloudflare Pages, the Render API and worker, persisted monitoring, and review display at earlier points in development.

ReviewPilot is a functional academic prototype. It has not met the documented release gates. The current validator cannot execute engineering tools because the approved executor is absent. Scripted evaluation verifies the scoring and output pipeline, while independently adjudicated live-model quality, incremental accuracy, and billed cost remain unknown. Two disposable webhook burst runs exceeded the proposed p95 acknowledgment ceiling. REQ-011 works with the mock provider, as confirmed by the user and supported by repository evidence. Real-provider acceptance and mailbox delivery remain unverified. The latest hosted service revisions and production governance settings are unverified.

## 2. Project Introduction

### 2.1 Background

The proposal describes code review as a necessary but potentially time-consuming and inconsistent part of software development. A reviewer must assess the local change and its implications for neighboring components, tests, and permissions. AI coding agents add another source of pull requests. The proposal anticipates greater demand for consistent review as these agents become more common. The supplied evidence contains no measured change in review volume or reviewer productivity. [Proposal, §§1–2, pp. 1–2](<../../../../../Downloads/project_proposal.pdf>)

### 2.2 Problem Statement

Repository owners and team leads may need to review several pull requests across multiple repositories while understanding how each change affects the application as a whole. ReviewPilot was designed to surface potential problems before a merge by automating an initial analysis and giving reviewers enough evidence to investigate individual findings. [Proposal, §2, pp. 1–2](<../../../../../Downloads/project_proposal.pdf>)

### 2.3 Proposed Solution

The original workflow calls for web authentication, GitHub connection, repository selection, and automatic reaction to pull-request creation and updates. It retrieves the diff and related code, asks an AI agent to assess defects, security concerns, and testing gaps, and uses engineering tools to check selected findings. A persisted report reaches the repository owner through the dashboard and email. The reviewer decides in GitHub whether to approve, request changes, reject, or merge. [Proposal, §§4–7, pp. 2–4](<../../../../../Downloads/project_proposal.pdf>)

### 2.4 Project Objectives

| Proposal objective | Outcome in the assessed tree |
| --- | --- |
| Automate first-pass review for selected GitHub repositories and continue processing with the dashboard closed | Signed event intake and asynchronous processing are implemented. Disposable workers processed synthetic reviews, and earlier hosted testing observed one real delivery and lifecycle. |
| Assess bugs, security concerns, and insufficient tests | Prompt and structured contract cover these categories. The detection rate of the live model is unknown. |
| Retrieve relevant repository information and compare diff-only with repository-aware review | Immutable, bounded retrieval is implemented. Scripted comparisons exercised context selection. Live incremental value is unmeasured. |
| Use tests, linting, static analysis or security scanning to substantiate selected findings | The validation contract and evidence path exist. Actual isolated execution is blocked. |
| Deliver structured, persistent, accessible reports through the dashboard and email | Persisted dashboard reports and review history exist. Email preferences and mock dispatch work. Mailbox delivery is unverified. |
| Preserve least privilege, protect secrets, validate webhooks, log activity, and maintain human oversight | Layered controls and advisory dispositions are implemented. Hosted grants, provider policy, and production operations still require verification. |
| Evaluate correctness, missed issues, false positives, severity and reviewer acceptance with controlled PRs | A frozen pilot and scoring harness exist. Independent labels, holdout, live comparisons, and reviewer acceptance remain open. |

[Proposal, §§6–13](<../../../../../Downloads/project_proposal.pdf>) · [Final evaluation evidence](../requirements/REQ-012-final-acceptance-report.md)

### 2.5 Target Users and Stakeholders

Repository owners and administrators authorize repositories, choose monitoring coverage, and decide what to do with reviews. Team leads and small teams use a shared first-pass workflow to prioritize investigation. Developers inspect evidence for their changes and respond through the normal GitHub workflow. Teams using AI coding agents receive the same event-driven review path for changes submitted by humans or agents. The refined repository requirements also identify security teams and reviewers as users of findings and supporting evidence. Project evaluators need reproducible cases and metrics. GitHub, the identity provider, the model provider, and the email service are integration participants. The stakeholder list describes project responsibilities and interests. Application permissions are enforced through the actual identity, GitHub-grant, and operator checks described below. [Proposal, §3](<../../../../../Downloads/project_proposal.pdf>) · [Attached SRS, §§1 and 4](<../../../../../Downloads/AI_Code_Review_Assistant_Requirements_Analysis%20(1).pdf>) · [Refined requirements, §3](../project_requirements.pdf)

### 2.6 Project Scope

The proposal targets GitHub and PR-triggered review, one primary language as an MVP constraint, three initial findings categories, context retrieval, automated validation, dashboard reporting, and email. JavaScript/TypeScript was an example, and the attached SRS leaves the formal language choice open. The refined repository requirements explicitly add branch and language administration, lifecycle actions, auditability, privacy, and a more demanding evaluation. Current language filters and multi-language fixtures establish broader implementation coverage for those mechanisms. They provide no evidence of equivalent review quality by language.

Implementation elaborations include pinned snapshots, replay-safe review admission, installation-level AI accounting, reconciliation, manual retries, explicit provenance and legacy UI behavior, disposition history and JSON export, retention and deletion controls, and a durable notification outbox. History and email preferences were already in the proposal. Branch/language policy and disposition/export are explicit in the refined PDF. REQ-004A is a later additional task. GitLab, Slack, automatic code fixes, and repository-wide refactoring remain outside the initial release. Automatic approval and merging are excluded from the assessed implementation, consistent with the current human-oversight requirement. The proposal also mentioned auto-merge as a possible future item, a separate decision from this MVP scope.

## 3. Requirements Analysis

### 3.1 Functional Requirements

The eight-page proposal gives the objectives. The 17-page attached *Requirements Analysis and Initial SRS* supplies 40 functional items, 14 nonfunctional items, business rules, use cases, and a consolidated SRS. It identifies inferences and questions explicitly and closes by calling for detailed acceptance criteria as follow-on work. The 12-page repository [refined requirements](../project_requirements.pdf) is a distinct source for the eight §4 functional clauses, eight §5 nonfunctional themes, nine §9 acceptance clauses, and the controlled pilot used by the repository’s REQ-001 and REQ-012 work. This report uses both baselines. For example, attached FR-01 means authentication, while repository FR-01 means repository administration. REQ-001 through REQ-012 are implementation work packages. Appendix A traces every attached FR and cross-references its consolidated SRS identifiers.

| Refined PDF clause and repository trace ID | Expected behavior | Implementation evidence | Verification evidence | Assessment |
| --- | --- | --- | --- | --- |
| §4.1 / FR-01 Repository administration | Connect a GitHub App, select eligible repositories, configure branch/language policies and enable or disable reviews | [GitHub routes](../../backend/app/github/routes.py), [repository routes](../../backend/app/repositories/routes.py), [policy](../../backend/app/repositories/policy.py) | Local authorization, monitoring and component coverage. Historical hosted evidence covers an existing connection and persisted selection. | Implemented but Not Fully Verified |
| §4.2 / FR-02 Event ingestion | Verify supported events, handle ineligible or duplicate events, acknowledge promptly, and queue durably | [Webhook routes](../../backend/app/webhooks/routes.py), [webhook service](../../backend/app/webhooks/service.py), [queue](../../backend/app/reviews/queue.py) | Local rejection and idempotency tests, historical real webhook, disposable burst misses p95 proposal twice | Implemented but Not Fully Verified |
| §4.3 / FR-03 Context retrieval | Acquire pinned comparison, nearby code, guidance, tests and dependency metadata with configured limits | [GitHub service](../../backend/app/github/service.py), [repository context](../../backend/app/reviews/repository_context.py) | Pinned mock comparisons, bounded retrieval tests, frozen synthetic context runs. Live relevance unmeasured. | Implemented but Not Fully Verified |
| §4.4 / FR-04 AI review | Assess correctness, security, reliability, and test gaps with confidence, location, evidence, impact and remediation | [Provider](../../backend/app/reviews/provider.py), [results](../../backend/app/reviews/results.py), [service](../../backend/app/reviews/service.py) | Contract, grounding, and scripted findings exercised. Current live detection unmeasured. | Implemented but Not Fully Verified |
| §4.5 / FR-05 Automated validation | Execute applicable tools in isolation, correlate evidence and show status | [Validation subsystem](../../backend/app/validation/), [executor](../../backend/app/validation/executor.py) | Synthetic evidence and safe unavailable path exercised. Approved executor absent. | Blocked |
| §4.6 / FR-06 Reporting | Persist and display a structured report and distribute it by email | [Review routes](../../backend/app/reviews/routes.py), [ReviewInbox](../../frontend/src/ReviewInbox.tsx), [outbox](../../backend/app/notifications/outbox.py) | Dashboard contract, historical browser observations and mock email; actual delivery and tool evidence open. | Implemented but Not Fully Verified |
| §4.7 / FR-07 Review lifecycle | Version or supersede reviews, avoid duplication, filter, acknowledge, dismiss with rationale, export | [Versions](../../backend/app/reviews/versions.py), [history](../../backend/app/reviews/history.py), [ReviewHistory](../../frontend/src/ReviewHistory.tsx) | Local backend and component coverage. Current protected hosted journeys pending. | Implemented but Not Fully Verified |
| §4.8 / FR-08 Failure handling | Retry transient errors, expose partial results, preserve diagnostics and notify users | [Recovery](../../backend/app/reviews/recovery.py), [reconciliation](../../backend/app/reviews/reconciliation.py), [delivery](../../backend/app/notifications/delivery.py) | Disposable worker recovery, local status/retry and mock email exercised. Full review broker-outage phase and live email remain open. | Implemented but Not Fully Verified |

### 3.2 Nonfunctional Requirements

| Baseline | Expected property | Assessment and boundary of evidence |
| --- | --- | --- |
| Attached NFR-01–04; refined §5 Security | Least privilege, credential protection, scoped access, signed intake, encryption, role restrictions and audit integrity | GitHub-grant checks, encrypted user credentials, signed webhook validation, operator controls and database audit protections have local evidence. Current hosted App permissions, encryption settings and roles were not inspected. |
| Refined §5 Prompt-injection defense | Separate untrusted code and instructions, sanitize data, protect secrets, constrain tools, log calls and authorize deterministically | Delimited inputs, screening, strict outputs and absence of model-controlled execution have local tests. Real behavioral resistance and actual executor isolation are open. |
| Refined §5 Privacy | Training-use approval, retention, deletion, redaction and data residency | Review-history technical controls and guarded purge are implemented. Policy approval, processor terms/settings, locations, host logs and backup handling remain open. |
| Attached NFR-05; refined §5 Observability | Log AI activity and correlate event, review, model, tool, errors, timing and cost safely | Controlled diagnostics, review versions, paid-attempt accounting, and numeric usage when available are implemented. Exact broker enqueue timing, correlation across all paths, hosted telemetry and billed cost remain incomplete. |
| Attached NFR-06–07 | Preserve human authority and prohibit autonomous approval or merge | Dashboard advisory content and scoped dispositions support human control. GitHub write-back for approval, changes or merging is outside the implemented workflow. |
| Attached NFR-08, NFR-14; refined §5 Quality | Measure hallucinations/false positives, precision, recall, validation yield, cost, latency and dispositions by relevant segments; validate selected findings | Scripted pilot and local timing are available. Live model metrics, tool yield, measured reviewer burden and billed cost remain open. |
| Attached NFR-09; refined §5 Performance and scalability/resilience | Background processing, fast acknowledgments, size-specific latency, concurrent work, rate limits, idempotency, backoff, dead-letter handling and missed-event recovery | Durable queue and recovery mechanisms have isolated and disposable coverage. The proposed p95 burst and queue targets were missed locally. Hosted scale and availability are undetermined. |
| Attached NFR-10–12 | One primary language for the MVP, GitHub compatibility, candidate AWS deployment | GitHub is the implemented platform. Language filtering and mixed-language pilot cases exist, with no approved primary-language acceptance result. Cloudflare Pages and Render are historically evidenced deployment choices. AWS was proposed. |
| Attached NFR-13; refined §5 Accessibility/usability | Structured findings with severity, evidence links, searchable history, accessible controls and responsive layout | Contract and component tests, historical desktop/mobile browser checks, and a narrower current synthetic retry fixture provide scoped evidence. Dashboard-wide keyboard, assistive-technology and responsive verification remain open. |

The attached SRS leaves processing time, expected concurrency, uptime, retention, backup and disaster recovery, accessibility standard, browser/device support, encryption details, maximum repository size, rate-limit behavior, and cost ceilings unquantified. Later project documents propose thresholds and implement bounded policies for some of these areas. Those proposals and configured defaults carry different authority from agreed acceptance targets or demonstrated production capacity. [Attached SRS, §3](<../../../../../Downloads/AI_Code_Review_Assistant_Requirements_Analysis%20(1).pdf>) · [REQ-003 evidence](../requirements/REQ-003-verification-report.md) · [Final traceability](../requirements/REQ-012-traceability-matrix.md)

### 3.3 Acceptance Criteria

The following outcomes retain the scope used by REQ-012. The IDs come from repository traceability for the nine clauses in §9 of the refined PDF.

| ID | Acceptance behavior | Evidence and outcome |
| --- | --- | --- |
| AC-001 | One job for an authorized supported delivery, with recorded delivery identifier | Unique admission and receipts exercised locally and on disposable infrastructure. Current hosted closed loop pending. **Partially Passed.** |
| AC-002 | Safely reject or ignore invalid signatures, unauthorized repositories, duplicate events and unsupported actions; log the reason | Local negative cases, policy and deduplication covered. Full outcome logging and hosted negative checks open. **Partially Passed.** |
| AC-003 | Analyze the current commit on update and identify the current review version | Pinned update/version tests exercised. Current hosted update and version navigation pending. **Partially Passed.** |
| AC-004 | Published findings have required schema and valid changed-file locations when available | Strict validation and scripted cases exercised. **Passed in tested contract scope.** |
| AC-005 | Upgrade confidence only with recorded tool evidence and expose contradictory evidence | Mock evidence and UI status covered. Actual executor and contradiction evidence pending. **Partially Passed.** |
| AC-006 | Retry by policy and distinguish partial or failed outcomes without misleading conclusions | Local failure branches and disposable recovery covered. Hosted failure paths pending. **Partially Passed.** |
| AC-007 | Unauthorized users cannot access code, findings, reports or history | Local masked and revoked-grant cases covered. Current hosted grant propagation pending. **Partially Passed.** |
| AC-008 | Reports are advisory and record the authorized reviewer’s final disposition per finding | Advisory and decision controls exercised. End-to-end authorized disposition coverage remains open. **Partially Passed.** |
| AC-009 | Meet agreed quality, safety, latency and cost thresholds and quantify retrieval/validation benefit | Scripted scoring and local load are available. Approved gates, real model, executor and holdout remain outstanding. **Blocked.** |

[Original criterion wording](../project_requirements.pdf) · [REQ-012 scenario register](../evaluation/REQ-012/scenarios.md) · [REQ-012 final matrix](../requirements/REQ-012-traceability-matrix.md)

### 3.4 Requirements Traceability and Status Method

Appendix A gives the original attached FR-by-FR inventory and the tables above document the refined baseline. The assessment uses **Implemented and Verified** for a defined behavior with direct evidence at its named layer, **Implemented but Not Fully Verified** for working code with material evidence gaps, **Partially Implemented** for an incomplete capability, **Not Implemented** where the requested mechanism was not found, and **Blocked** for delivery or acceptance that depends on an unavailable prerequisite. These judgments do not add original requirements or imply deployment. The detailed repository matrix further decomposes the refined functional, nonfunctional and acceptance clauses into 71 rows. [REQ-001 gap analysis](../requirements/REQ-001-gap-analysis.md) · [REQ-001 traceability](../requirements/REQ-001-traceability-matrix.md) · [REQ-012 traceability](../requirements/REQ-012-traceability-matrix.md)

## 4. System Architecture and Technology Stack

### 4.1 Architecture Overview

The browser is the authenticated control and reporting surface. FastAPI enforces identity and authorization, handles event admission, and serves persisted results. PostgreSQL is the source of record for review state. Redis transports Celery tasks, while a worker performs network-bound retrieval and analysis and Celery Beat schedules eligible recovery work. The database commit precedes publish, so a queue publication failure can leave recoverable work in storage. This design removes the AI request from the webhook response path, although admission itself can still incur latency.

```mermaid
flowchart LR
    User[Repository reviewer] --> UI[React dashboard]
    UI --> Clerk[Clerk]
    UI --> API[FastAPI]
    GitHub[GitHub App and REST API] -->|signed PR event| API
    API <-->|current grants and installation| GitHub
    API <--> DB[(PostgreSQL)]
    API --> Queue[(Redis)]
    Beat[Celery Beat] --> Queue
    Queue --> Worker[Celery worker]
    Worker <-->|pinned diff and optional context| GitHub
    Worker -->|screened input| AI[OpenAI Responses]
    AI -->|structured findings| Worker
    Worker --> Validation[Validation contract and executor admission]
    Worker -->|review state and notification intents| DB
    Queue --> Mail[Notification task]
    Mail <--> DB
    Mail --> Provider[Mock or configured Resend adapter]
```

The validation box represents a software boundary. The checked-in production selector returns unavailable. The older [architecture diagram](../architecture.md) is useful for the original request path but stops at migration 0006 and predates retrieval, independent validation scaffolding, recovery and notification code. Current evidence is in [FastAPI wiring](../../backend/app/main.py), [Celery wiring](../../backend/app/celery_app.py) and [migrations](../../backend/alembic/versions/).

### 4.2 Frontend

React and TypeScript implement the workspace, with Vite building static assets. The application organizes navigation into Overview, Repositories, Reviews and Settings. Clerk supplies sign-in and session tokens. The SPA requests authorized backend data and displays loading, failure, empty and completed states. It refreshes review state while the worker runs. Monitoring, history, notification settings and governance each have dedicated views or components. [App](../../frontend/src/App.tsx) · [Dashboard](../../frontend/src/Dashboard.tsx) · [ReviewInbox](../../frontend/src/ReviewInbox.tsx) · [Package manifest](../../frontend/package.json)

### 4.3 Backend

FastAPI exposes GitHub connection, repositories, signed webhooks, reviews, settings and governance endpoints. Pydantic validates inputs and response contracts. The route layer coordinates authorization, request handling and serialization. Service modules handle snapshot retrieval, prompt construction, result validation, quotas, recovery, history and notification delivery. The protected read path applies repository scope to report details, history, exports and finding operations. [Main application](../../backend/app/main.py) · [Review routes](../../backend/app/reviews/routes.py) · [Review processor](../../backend/app/reviews/service.py)

### 4.4 Database

SQLAlchemy maps application entities and PostgreSQL provides transactions, constraints and row locking for concurrency-sensitive paths. Alembic revisions 0001–0016 evolve the schema through identity and authorization, delivery deduplication, provenance, encrypted credentials, AI protection, retry lineage, richer findings and validation, durable recovery, review history, monitoring policies, governance and notification outbox. A user connects to GitHub and subscribes to repositories. A repository contains PRs. PRs have version and attempt records, whose findings, decisions and validation evidence are stored under the corresponding review. Webhook receipts and paid-attempt ledgers preserve delivery and cost integrity. Governance policy and audit history and per-user notification preferences have dedicated models. [Models](../../backend/app/models/) · [Migrations](../../backend/alembic/versions/)

### 4.5 Background Processing

Redis backs Celery. Worker tasks conditionally claim a queued row in PostgreSQL, and the claim identifies the attempt authorized to write its results. Beat schedules dispatch recovery, due retry and other maintenance jobs under configured rules. Durable review state supports broker interruption and stale attempt recovery. Before OpenAI egress the system reserves a paid attempt under a quota policy, checks current authorization, and records controlled outcomes. A stale attempt with ambiguous paid work is handled without an automatic replay of that call. [Tasks](../../backend/app/reviews/tasks.py) · [Recovery](../../backend/app/reviews/recovery.py) · [Quotas](../../backend/app/reviews/quotas.py) · [Celery configuration](../../backend/app/celery_app.py)

### 4.6 External Integrations

The GitHub App provides installation-scoped API access and signed webhook delivery. The connection flow tracks callback state, verifies GitHub identity and access, and stores encrypted user credentials where required. The worker uses GitHub REST APIs for repository and PR data. Clerk issues identity tokens that the backend validates against configured identity parameters. OpenAI Responses supplies structured candidate findings under a pinned application contract. The email subsystem supports a mock provider and a Resend adapter. [GitHub access](../../backend/app/github/access.py) · [Authentication providers](../../backend/app/auth/providers.py) · [OpenAI provider](../../backend/app/reviews/provider.py) · [Email providers](../../backend/app/notifications/provider.py)

### 4.7 Deployment Architecture

| Component | Configured or historical role | Verification boundary |
| --- | --- | --- |
| Cloudflare Pages | Vite frontend with Pages Functions proxying same-origin API requests; checked-in Vercel rewrite is an alternate deployment path | Earlier browser reports observed the hosted app and API responses. A later preview incident was tracked independently. Current rollout unverified. |
| Render | FastAPI origin and separate Celery worker | Earlier evidence shows real webhook acceptance and worker receipt. The November provider investigation identifies worker deployment of REQ-004 merge `42b5842`. Current API/worker/Beat pairing and revisions are unverified. |
| Neon | Hosted PostgreSQL used for application records | Persistence observed through the API during earlier testing. Direct Neon inspection, migration level, backups and production role settings were unverified. |
| Redis | Celery message and result infrastructure | Broker connectivity and one normal hosted lifecycle historically observed. Selected local Docker infrastructure tests used real Redis. Hosted failure behavior remains unverified. |
| Local Compose | Disposable PostgreSQL/Redis and application components for repeatable testing via the performance Compose file. The root Compose file is a placeholder. | REQ-012 service runs operated on archived base code with isolated ports and project naming. |

[Pages proxy](<../../frontend/functions/api/[[path]].js>) · [Vercel configuration](../../frontend/vercel.json) · [Performance Compose](../../backend/tests/performance/compose.yaml) · [Root Compose placeholder](../../docker-compose.yml) · [Earlier hosted report](../../reviewpilot_e2e_test_report.md) · [Stage 3 browser evidence](../testing/browser_test_report.md) · [November worker incident](../debugging/DEBUG-001-ai-provider-request-failure.md)

The original proposal offered AWS, Node.js, vector retrieval, Bedrock and SES as candidates. The built system uses a Python backend, deterministic retrieval, OpenAI and a mock/Resend email interface. The repository contains deployment integration files and an empty tracked GitHub Actions directory placeholder. There is no checked-in GitHub Actions workflow to establish automated CI gates or deployment promotion. Host-side build and release behavior is evidenced only where observed and recorded.

## 5. Implemented Application Features

### 5.1 User Authentication

The user signs in through Clerk. Protected views request a bearer token, and the backend independently verifies the token and resolves or synchronizes the local identity. UI routing and server-side authorization are separate controls. The backend includes an OIDC alternative while the web frontend uses Clerk. Local tests cover malformed, expired and invalid tokens. Earlier hosted inspection observed sign-in, sign-out and protected route behavior. [Authentication dependencies](../../backend/app/auth/dependencies.py) · [Identity providers](../../backend/app/auth/providers.py) · [Clerk tests](../../backend/tests/test_clerk_auth.py)

### 5.2 GitHub Integration

An authenticated user connects GitHub through App authorization and installation. The callback verifies short-lived state and installation/user eligibility. Repository discovery intersects the relevant grants. Subsequent reads and sensitive operations verify live access, and disconnect or upstream loss of access removes eligibility. Webhook authentication uses the raw request body and the App signing secret. Historical hosted evidence used an existing installation. Local cases cover callback integrity, user identity, access and revocation. [GitHub routes](../../backend/app/github/routes.py) · [Access checks](../../backend/app/github/access.py) · [SEC-002](../security/SEC-002-implementation-report.md)

### 5.3 Repository Monitoring

In Repositories the user selects accessible repositories and saves monitoring selections. A subscription ties a user and repository to a connection. Branch and language policy restrict automatic coverage, and eligibility rules apply on the review intake path. Multiple subscriptions can share repository-level analysis while protected reads still require a valid user grant. Policy tests exercise persistence, strict inputs and exclusion before paid review work. Current hosted setting changes were outside the verified browser scope. [Monitoring UI](../../frontend/src/MonitoringPolicy.tsx) · [Policy code](../../backend/app/repositories/policy.py) · [REQ-009](../requirements/REQ-009-implementation-report.md)

### 5.4 Automated AI Code Review

Signed `opened`, `synchronize` and `reopened` PR events can initiate an eligible review. The webhook service deduplicates delivery and PR/head identity, persists the review, and dispatches background work. The worker checks access and pins the base/head comparison to immutable commits. The input is screened before OpenAI receives it. Strict parsing and location checks gate publication. A successfully analyzed PR can have zero findings. Controlled failure and uncertain legacy provenance have different UI treatments. Tests cover application behavior with scripted or substituted provider responses. [Webhook service](../../backend/app/webhooks/service.py) · [Review processor](../../backend/app/reviews/service.py) · [Result validation](../../backend/app/reviews/results.py)

### 5.5 Repository Context Retrieval

When enabled, the processor requests bounded supplemental content from the pinned snapshot. Candidate ranking uses repository signals such as changed files, imports or related paths, test companions, dependency and configuration files, and eligible guidance. It applies path/type filters, excerpt ranges, and bounded request and size budgets. It screens selected content before egress and retains provenance for supported context. Retrieval can fall back to a diff-only request when no supplemental context is selected. This is a deterministic repository-aware form of retrieval-augmented generation. There is no active embedding or vector search pipeline. The chunk schema alone does not establish a chunking/indexing workflow. [Context retrieval](../../backend/app/reviews/repository_context.py) · [REQ-004](../requirements/REQ-004-implementation-report.md)

### 5.6 Code Validation

After analysis, the validation subsystem can prepare pinned snapshot data and a bounded job for an allowlisted tool. The code models tool identity, limits, structured results, evidence correlation, and validated, unvalidated, contradicted or not-applicable labels. The pinned policy covers selected Ruff and Bandit checks for Python. Reviewed-repository unit and integration test runners are absent. The UI distinguishes missing or unavailable validation from observed tool evidence. Local tests inject replies to exercise that contract. `approved_executor()` returns `None` in the current source. Validation-enabled reviews can preserve available AI findings as Partial when independent evidence is unavailable. Actual linting, scanning, testing, network isolation and resource enforcement remain blocked. [Validation service](../../backend/app/validation/service.py) · [Executor](../../backend/app/validation/executor.py) · [REQ-006](../requirements/REQ-006-implementation-report.md)

### 5.7 Review Results and Dashboard

The review detail presents summary, findings and controlled errors. Current-contract findings carry category, severity, confidence, path and line range, evidence, impact and remediation. Pinned links support inspection on GitHub where valid, and validation information appears separately from the model’s reasoning. The UI distinguishes completed analysis with or without findings, incomplete validation, and historical rows lacking proof of analysis. The application enforces required fields and grounding, while the factual merit of individual findings still requires reviewer evaluation. [ReviewInbox](../../frontend/src/ReviewInbox.tsx) · [Results](../../backend/app/reviews/results.py) · [REQ-005](../requirements/REQ-005-implementation-report.md)

### 5.8 Review Lifecycle Management

The top-level states are **Queued**, **Running**, **Completed**, **Partial**, and **Failed**. A transient stage failure can be retried with a bounded delay before exhaustion. Stale claims, dispatch recovery, dead-letter outcomes, and missed event reconciliation have dedicated logic. A reviewer with current scope can choose **Retry Review** on an eligible Failed attempt. The server resolves a current, open, unmerged PR and its snapshot, enforces quota and uniqueness, and creates a linked child. Repeated requests can resolve to the existing child. The failed original remains in history. Local and disposable tests exercised recovery and races. The synthetic browser fixture exercised keyboard retry, announcements and the attempt link. [Retry](../../backend/app/reviews/retry.py) · [Recovery](../../backend/app/reviews/recovery.py) · [Reconciliation](../../backend/app/reviews/reconciliation.py) · [REQ-004A](../requirements/REQ-004A-manual-review-trigger.md) · [REQ-007](../requirements/REQ-007-implementation-report.md)

### 5.9 Review History and Human Feedback

Reviews retain immutable snapshot/version associations and show current and superseded results. Users can search and filter authorized history, inspect versions, acknowledge, dismiss with rationale, or escalate eligible findings. The application records attributed disposition events and checks for conflicts on updates. The scoped export produces a JSON representation for authorized users. Each action is advisory. Final GitHub actions still belong to the human reviewer. [History and decision code](../../backend/app/reviews/history.py) · [ReviewHistory](../../frontend/src/ReviewHistory.tsx) · [REQ-008](../requirements/REQ-008-implementation-report.md)

### 5.10 Security Features

The system applies current repository grants at protected interfaces and around worker boundaries. Webhook handling validates signatures and bounds input. The provider layer treats repository content as untrusted data, uses a separate instruction boundary, screens decoded input and results for secrets, and validates structured output. Tool decisions remain application-controlled. Installation-level concurrency and a durable paid-attempt ledger limit duplicate calls and runaway spend. These are defense mechanisms whose regressions were tested locally. Current hosted permissions, model behavior on adversarial inputs and the real executor boundary remain open. [Screening](../../backend/app/security/screening.py) · [Paid attempt admission](../../backend/app/reviews/admission.py) · [SEC-003](../security/SEC-003-implementation-report.md) · [SEC-004](../security/SEC-004-implementation-report.md) · [SEC-005](../security/SEC-005-security-regression-report.md)

### 5.11 Data Governance

The governance view exposes authorized policy, deletion previews and scoped audit events. Trusted operators manage policy revisions and retention holds through the backend governance boundary. Retention deletes eligible review-history data with guards for held or active records and external cleanup evidence where required. Audit integrity and permissions are supported by database controls. Diagnostics are designed to keep secrets and raw code out of ordinary events. Review-history retention scope differs from account data, repository metadata, provider copies, logs and backups. Production retention values, relevant provider settings, residency, and operating approval remain open. [Governance routes](../../backend/app/governance/routes.py) · [Retention implementation](../../backend/app/governance/retention.py) · [Governance policy](../security/REQ-010-data-governance-policy.md) · [REQ-010](../requirements/REQ-010-implementation-report.md)

### 5.12 Email Notifications

Settings exposes outcome preferences for Completed, Partial and terminal Failed reviews. Eligible outcome events generate durable intents in the notification outbox. Dispatch checks current grants and preferences, limits message content to safe outcome information and a dashboard link, and records delivery state with retry/backoff and deduplication. Email failure is isolated from the review outcome. The user confirmed REQ-011 works with `provider = 'mock'`, and tests cover mock submission, PostgreSQL concurrency and Redis dispatch recovery. The Resend adapter is implemented. Live API acceptance, sender verification, and delivery to a real inbox remain unverified. [Email settings UI](../../frontend/src/NotificationSettings.tsx) · [Notification code](../../backend/app/notifications/) · [REQ-011](../requirements/REQ-011-implementation-report.md)

## 6. System Workflow

1. The reviewer signs in, authorizes a GitHub App connection, and selects repositories and policy coverage.
2. A human or AI coding agent opens or updates a PR. GitHub delivers a signed event. FastAPI bounds the request, verifies its signature, evaluates eligibility and resolves duplicates.
3. The API commits eligible work in PostgreSQL and requests Celery dispatch. The worker atomically claims it as Running. A durable queued row can be recovered if dispatch fails.
4. The worker checks authorization, pins GitHub metadata and the comparison, and gathers approved supplemental context when enabled. It screens provider-bound data, checks limits and authorization at egress, and sends the structured OpenAI request.
5. The worker validates output shape and code references and handles the optional independent validation stage. Missing validation can produce a Partial report with AI findings. Some transient failures are retried, while terminal failure is shown as Failed with controlled diagnostics. Completed represents a successful analysis with or without findings under its configured stage policy.
6. The worker persists outcome and provenance. The dashboard fetches only authorized data and exposes the review, evidence and version state. An eligible user can record a disposition or request a manual retry. Human PR actions occur in GitHub.
7. If an eligible subscriber enabled notifications, the durable outbox drives asynchronous delivery using the configured provider. In the verified mock configuration the provider records a simulated acceptance.

[Webhook entry point](../../backend/app/webhooks/routes.py) · [Worker path](../../backend/app/reviews/tasks.py) · [Review reads and actions](../../backend/app/reviews/routes.py) · [Delivery](../../backend/app/notifications/delivery.py)

## 7. Implementation Approach and Development Process

Repository history shows successive pull-request merges and changes spanning code, tests and schema. The early system established GitHub connection, repository monitoring, webhook-to-worker dispatch and inbox persistence. A later processor added pinned diff retrieval and structured AI analysis. SEC work hardened authorization, screening, deduplication and accounting. REQ-002/003 established a controlled pilot and disposable-infrastructure checks. REQ-004/004A and REQ-005 then added context, manual retry and a richer output/UI contract. REQ-006–011 added validation scaffolding, recovery, user review management, policies, governance and notification delivery. This progression reflects reviewable module increments, with feature-branch PR history visible through merge #39 for REQ-011. The REQ-012 changes and evidence are in the assessed working tree beyond the base revision.

Database changes use sequential Alembic revisions and preserve selected historical states through backfills and nullable provenance. Tests span isolated backend contracts, frontend Node component tests, opt-in infrastructure selections and browser observations. The development and hosted deployment paths are distinct. Repository history establishes integration branches and PRs. Local runner and host evidence establish scoped execution. The empty Actions directory leaves no checked-in CI/CD workflow for this assessment to verify. [README](../../README.md) · [Implementation backlog](../requirements/REQ-001-implementation-backlog.md) · [Backend README](../../backend/README.md) · [Frontend README](../../frontend/README.md) · [Runner evidence](../evaluation/REQ-012/test-results.json)

## 8. Testing and Quality Assurance

### 8.1 Unit and Component Testing

Backend coverage includes authentication, GitHub transport behavior, event validation, filtering and deduplication, provider request and response contracts, context ranking, finding location rules, state transitions, governance, notifications and evaluator scoring. Component tests cover repository state, callback, inbox, settings, policy, history and review actions. These tests use controlled data and substituted boundaries to exercise specific contracts. [Backend tests](../../backend/tests/) · [Frontend tests](../../frontend/tests/)

### 8.2 Integration and Security Testing

The Stage 2 suite connected application paths under SQLite and mocked upstreams. REQ-003 and REQ-012 also ran selected workflows with disposable PostgreSQL, Redis and Celery prefork/Beat. Disposable runs established uniqueness under contention, quota accounting and rollback, committed revocation at a pre-AI boundary, worker recovery, migration behavior, and notification dispatch after Redis interruption. Security regressions covered out-of-scope report/history/export, sanitized diagnostics, strict input and secret screening, and safe model/tool boundary behavior. GitHub and OpenAI were simulated in the infrastructure tests. Hosted grant propagation, adversarial live-model behavior and actual executor isolation remain unverified. [Stage 2 report](../testing/test_report.md) · [REQ-003](../requirements/REQ-003-verification-report.md) · [SEC-005](../security/SEC-005-security-regression-report.md) · [REQ-012](../requirements/REQ-012-final-acceptance-report.md)

### 8.3 Performance Testing

REQ-012 exercised an archived copy of the base revision with real disposable PostgreSQL 16, Redis 7, FastAPI and Celery prefork, plus simulated GitHub/OpenAI. Each size band had 20 paired cases. All 60 reached terminal completion. Percentiles below are per interval and per band. They cannot be added to infer other percentile measures.

| PR size | Webhook p50 / p95 (s) | Admission to claim p50 / p95 (s) | Claim to terminal p50 / p95 (s) | Admission to terminal p50 / p95 (s) |
| --- | ---: | ---: | ---: | ---: |
| Small | 0.89 / 2.90 | 17.43 / 31.20 | 2.33 / 6.47 | 19.69 / 33.51 |
| Medium | 0.89 / 2.94 | 17.92 / 32.24 | 2.31 / 6.38 | 20.21 / 34.53 |
| Large | 0.91 / 2.94 | 18.41 / 32.19 | 2.34 / 2.92 | 21.30 / 34.51 |

Each of two 500-request bursts admitted 100 unique jobs and identified 400 duplicates. The p95/p99 values were 1.99/3.22 s initially and 1.23/1.37 s on the idle rerun. Both exceeded the proposed 1 s p95 target. The first exceeded the proposed 3 s p99 target. Admission-to-claim p95 exceeded the proposed 30 s target in all three paired bands, while reported client-send-to-claim startup p95 remained below the proposed 35 s target. The local completion percentiles were below proposed size-band ceilings of 60/90/150 s. The environment and fake provider delay limit direct transfer to hosted latency. Earlier Stage 2 workload attempts were blocked by unavailable infrastructure. The REQ-012 runs add distinct evidence and do not revise those earlier results. [Performance JSON](../evaluation/REQ-012/performance.json) · [REQ-012 interpretation](../requirements/REQ-012-final-acceptance-report.md) · [Stage 2 results](../testing/test_report.md)

### 8.4 Reliability Testing

Prefork/Beat recovered a staged stale attempt 62.89 seconds after the tested restart and age setup. The original ambiguous paid call was preserved without replay. A worker load exercised 600 task messages against 300 logical reviews with 300 simulated provider calls. Local tests also exercised partial preservation, transient failures, retry exhaustion, lease recovery, manual retry races and reconciliation. The review Redis socket-outage segment of PT-001 never ran because each burst failed an earlier latency assertion. A separate notification Redis recovery test did execute. These observations cover selected failure scenarios, with no measured hosted failure rate or disaster-recovery objective. [Disposable performance evidence](../evaluation/REQ-012/performance.json) · [Scenario register](../evaluation/REQ-012/scenarios.md)

### 8.5 End-to-End and Usability Testing

An earlier live test observed an authorized GitHub PR event after a recorded webhook routing correction, a Render API 202, worker receipt and a persisted inbox row. The deployed processor at that point was a placeholder. The October 13 browser report subsequently observed an existing completed report with two Medium findings at a displayed commit, failed and unverified records, protected navigation, and readable mobile behavior. The private PR comparison was blocked and that run did not trigger a fresh full workflow. The November historical provider logs add evidence of live OpenAI request outcomes, including a successful response before a subsequent authentication rejection. These observations do not establish the latest version end to end. [Early end-to-end report](../../reviewpilot_e2e_test_report.md) · [Stage 3 browser report](../testing/browser_test_report.md) · [Verified mobile screenshot](../testing/evidence/browser/10-mobile-finding.jpg) · [Provider incident](../debugging/DEBUG-001-ai-provider-request-failure.md)

A current synthetic fixture exercised the real ReviewInbox and application CSS with scripted data. Keyboard navigation reached the retry button, exposed feedback after errors and successful queuing, and reached the linked attempt. Focus returned to the document after the button disabled. At the reported 375 px viewport the document scroll width was 360 px. Hosted installation, live revocation, full keyboard paths, assistive technology, export, deletion and conflict scenarios remain open. [REQ-012 browser evidence](../requirements/REQ-012-final-acceptance-report.md)

### 8.6 AI Review Quality Evaluation

REQ-002 froze 25 controlled cases, with 18 seeded defects, three test gaps and four clean controls. The immutable overlays share a base and are checked by digest. The pilot covers 18 Python, six TypeScript and one SQL case, all small under the REQ-003 bands. The early diff-only run used scripted model responses. It recorded 20 true positives, one false positive and one false negative, with 13 of 14 High/Critical issues recalled. Its three unflagged clean cases are PR-level results. REQ-012 explicitly avoids combining PR-level negatives with finding-level outcomes for accuracy or false-positive rate.

REQ-012 ran four modes on the same cases and current finding contract. A is diff only, B adds approved retrieval, C requests validation on diff-only analysis, and D requests both. There were three repeats per mode and 300 total scripted completions. The repeated scores were identical across modes because the provider was scripted. B and D exercised bounded retrieval. All 150 C/D cases reached validation and returned executor unavailable. The results show reproducible application and evaluator behavior.

| Metric | Observed per 25-case repeat | Interpretation |
| --- | --- | --- |
| Finding TP / FP / FN | 20 / 1 / 1 | Scripted matching, omission and false finding accounting |
| Precision / recall / F1 | 95.2% / 95.2% / 95.2% | Scripted micro scores |
| High/Critical recall; test-gap recall | 13/14; 3/3 | Scripted category coverage |
| False discovery rate; false findings per PR | 1/21 (4.76%); 0.04 | Finding-level false discovery and per-PR reviewer noise metric |
| Clean controls | 3 unflagged, 1 false alarm | One alarm in four controls |
| Raw vs published candidates | 22 vs 21 | Exact duplicate removed |
| Schema and changed-file locations | 25/25 | Contract compliance on scripted inputs |
| Evaluator median of run medians, A/B/C/D | 4.07 / 6.84 / 4.20 / 7.34 ms | Offline evaluator timing |
| Tool validation yield | Unavailable in C/D | No tool executed |
| Live-model quality, spend and invoice sample | Zero live cases and zero invoices sampled | Per-review dollar cost unknown |

The proposal also calls for severity accuracy and human acceptance. The repository has no independent reviewer votes or approved holdout. The assessment therefore has no reliable live estimate for those outcomes, hallucinations, reviewer time or incremental benefit. Proposed quality gates are at least 85% precision, at least 80% recall, fewer than 0.5 false findings per PR, and no high-severity recall regression. REQ-012 calls for approval of these and other release gates, repeated paired live comparisons, a representative untouched holdout and independent adjudication. [REQ-002 baseline](../evaluation/REQ-002-baseline-report.md) · [REQ-012 protocol](../evaluation/REQ-012/protocol.md) · [Scorecard](../evaluation/REQ-012/scorecard.json)

### 8.7 Test Results Summary

| Evidence | Observed results | Scope |
| --- | --- | --- |
| Stage 2 backend regression | 319 passed, 0 failed, 2 blocked skips | Historical isolated backend suite |
| Stage 2 frontend tests and build | 28 passed, 0 failed/skipped; build passed | Historical component and static build |
| Stage 3 browser | 13 pass, 0 fail, 6 blocked | Earlier Cloudflare-hosted app and existing data |
| REQ-012 backend working tree | 747 passed, 0 failed, 26 skipped, 0 deselected | Local regressions including new evaluator and telemetry behavior |
| REQ-012 disposable service selection | 25 passed, 1 failed, 0 skipped, 143 deselected | Base revision, local infrastructure, simulated GitHub and OpenAI |
| REQ-012 disposable rerun and manual retry selection | 4 passed, 1 failed, 0 skipped, 31 deselected | Overlapping selections, burst failure reproduced |
| REQ-012 frontend | 57 passed, 0 failed/skipped; build passed | Node component tests and TypeScript/Vite build |
| REQ-012 synthetic browser | Scoped retry, status and mobile observations | Component fixture outside automated runner totals |
| REQ-012 model evaluation | 300 scripted completions; no live calls | Scoring and data pipeline evidence |
| REQ-011 email | Mock acceptance and durable delivery controls exercised | Real-provider acceptance and mailbox delivery unverified |

The disposable selections cover the 26 working-tree skips with overlap, including already-exercised boundary cases. Both failures are executions of PT-001. Totals describe separate runs and should stay separate. This report reviews archived evidence. No application test suite, provider evaluation, hosted workflow or production verification was rerun for this report. [Stage 2 logs and XML](../testing/evidence/) · [Final runner evidence](../evaluation/REQ-012/test-results.json)

## 9. Challenges and Technical Solutions

| Challenge and impact | Implemented response and remaining risk |
| --- | --- |
| GitHub webhook routing previously bypassed the hosted API, so normal review dispatch did not occur | An earlier approved routing correction sent deliveries directly to Render. Actual redelivery returned 202 and produced a persisted review. Current delivery routing was not reverified. [Early hosted test](../../reviewpilot_e2e_test_report.md) |
| Duplicate events, broker delivery and racing workers could duplicate review or provider work | Durable delivery and PR/head constraints, atomic claims, paid-attempt accounting, and recovery paths exercise idempotency across those layers. Local contention evidence is strong for the tested scenarios. Hosted outage and representative concurrency remain open. [SEC-004](../security/SEC-004-implementation-report.md) |
| Repository access can change between discovery, analysis and report reads | Current user and installation checks, rechecks immediately before outbound AI requests, and controlled grant handling mitigate timing gaps. Disposable committed-revocation tests exercised the protected boundary. Current hosted revocation propagation is unverified. [SEC-002](../security/SEC-002-implementation-report.md) · [REQ-012](../requirements/REQ-012-final-acceptance-report.md) |
| Mutable branches and incomplete diffs could produce incorrect locations or unsupported context | Immutable base/head comparison, bounded retrieval, provenance and strict location checks preserve a reproducible basis. Large, incomplete and unsupported inputs remain subject to configured limits. [REQ-004](../requirements/REQ-004-implementation-report.md) · [REQ-005](../requirements/REQ-005-implementation-report.md) |
| Private code and secret-like content can reach external services or influence model behavior | Screening and constrained structured inputs/outputs enforce application boundaries. Isolation remains fail-closed for validation. Live model resistance and hosted data-handling controls are open. [SEC-003](../security/SEC-003-implementation-report.md) · [REQ-006](../requirements/REQ-006-implementation-report.md) |
| Provider rejections were previously collapsed into a generic failure category | The November incident recorded an OpenAI HTTP 401 after review admission. The adapter gained controlled diagnostic fields to distinguish provider failure modes. The exact cause of that 401 and live closure are unverified. [DEBUG-001](../debugging/DEBUG-001-ai-provider-request-failure.md) |
| Cloudflare preview publishing stalled after an otherwise successful build | Incident review compared the preview with known deploys and confirmed local build and proxy coverage. The original preview remained unverified in the incident record. [BUG-001](../debugging/BUG-001-cloudflare-pages-deployment.md) |
| Review updates and retries could obscure which result belongs to which snapshot | Versions, current/superseded markers and retry lineage retain prior review state and tie findings and decisions to their attempt. Hosted update and browser conflict handling remain open. [REQ-004A](../requirements/REQ-004A-manual-review-trigger.md) · [REQ-008](../requirements/REQ-008-implementation-report.md) |
| Delivery errors must not undo a persisted review | Durable notification intents, independent dispatch and retry isolate email failures. Local infrastructure and mock evidence support the mechanism. Real delivery is unverified. [REQ-011](../requirements/REQ-011-implementation-report.md) |

## 10. Current Project Status

### 10.1 Module Status

| Module | Planned functionality | Implemented functionality | Verification status | Remaining work |
| --- | --- | --- | --- | --- |
| Identity and GitHub | Authorized connection and repository access | Clerk, App callback, protected routes and grant checks | Local contracts and earlier hosted existing-session observations | Verify current install, reconnect, revocation and deployed role settings |
| Monitoring and intake | Repository filters and prompt async admission | Repository, branch and language selection, signed ingress and deduplication | Local and disposable coverage, historical real delivery | Reproduce and diagnose proposed acknowledgment and queue target misses |
| Review and context | Immutable PR analysis with nearby evidence | Pinned retrieval, screening, ranked excerpts and structured AI output | Contract and scripted comparison evidence; earlier provider observations | Establish current hosted behavior, live quality, grounding and cost |
| Independent tools | Run applicable tools in isolation | Policy, adapter contracts and evidence correlation | Synthetic replies and unavailable path | Admit a credential-free executor and verify real evidence and isolation |
| Reporting and human review | Reports, versions, history, dispositions, export | Structured dashboard, saved reviews, authorized actions and JSON export | Local contracts and earlier hosted report observation | Current protected journey, accessibility and reviewer acceptance testing |
| Recovery | Retry, partial results and durable terminal state | Queue leasing, backoff, reconciliation, dead-letter handling, manual lineage | Disposable selected recovery and local mocks | Review broker outage and hosted recovery verification |
| Governance | Retention, deletion, audit, privacy controls | Policy history, review purge guards, metadata and protected views | Local/DB controls and rollback tests | Policy sign-off, hosted roles, residency, backup, logs and provider settings |
| Notification | Preferences and outcome delivery | Outbox, safe content and mock/Resend adapters | Mock success and disposable infrastructure | Real-provider acceptance and mailbox delivery |
| Evaluation | Compare quality, safety, latency and cost | Frozen pilot, four-mode harness, telemetry, scorecard and acceptance report | 300 scripted completions and selected infrastructure runs | Live paired and holdout runs, independent adjudication, threshold approval |

### 10.2 Implementation Work Packages

| Work package | Evidence-based progress |
| --- | --- |
| REQ-001 | Gap analysis, requirements matrix and backlog available. Refined baseline status is extended by REQ-012. [Gap analysis](../requirements/REQ-001-gap-analysis.md) |
| REQ-002 | Frozen pilot and scripted diff-only reference delivered. Live baseline and adjudication pending. [Baseline](../evaluation/REQ-002-baseline-report.md) |
| REQ-003 | Disposable infrastructure verification established. Earlier findings and thresholds retain their historical environment. Later regressions exercise subsequent authorization changes. [Report](../requirements/REQ-003-verification-report.md) |
| REQ-004 | Bounded repository-aware retrieval implemented and covered with controlled inputs. Comparative live utility remains open. [Report](../requirements/REQ-004-implementation-report.md) |
| REQ-004A | Additional task. Authorized Failed-attempt retry, durable lineage and UI feedback implemented and tested. Current hosted verification open. [Report](../requirements/REQ-004A-manual-review-trigger.md) |
| REQ-005 | Versioned finding/report contract, grounding and dashboard implemented and tested locally. [Report](../requirements/REQ-005-implementation-report.md) |
| REQ-006 | Validation policy and evidence contracts implemented. Real execution blocked by missing approved executor. [Report](../requirements/REQ-006-implementation-report.md) |
| REQ-007 | Partial results, bounded stage retry and recovery implemented and exercised locally. Hosted behavior open. [Report](../requirements/REQ-007-implementation-report.md) |
| REQ-008 | Scoped history, versioning, finding decisions and export implemented and tested locally. [Report](../requirements/REQ-008-implementation-report.md) |
| REQ-009 | Branch and language monitoring policies implemented with pre-AI eligibility coverage. [Report](../requirements/REQ-009-implementation-report.md) |
| REQ-010 | Review governance controls implemented. Formal policy and production evidence open. [Report](../requirements/REQ-010-implementation-report.md) |
| REQ-011 | Durable notifications and preference controls implemented. Mock provider working; live email unverified. [Report](../requirements/REQ-011-implementation-report.md) |
| REQ-012 | Local acceptance evaluation and evidence package available in the working tree. Delivery partially completed; AC-009 blocked. Release recommendation is Not Ready for Release. [Report](../requirements/REQ-012-final-acceptance-report.md) |

### 10.3 Deployment and Release Readiness

Earlier hosting evidence supports Cloudflare UI, a Render API/worker path, and persisted data, together with a point-in-time broker observation. This report uses those observations at their documented revision and scope. It cannot establish the current hosted configuration, code parity, migration level or production reliability from the available evidence.

ReviewPilot is ready for continued controlled acceptance work as a prototype. Broader release remains gated by acknowledgment and queue latency, real validation execution, live-model quality and cost, hosted authorization, accessibility, approved governance, and live notification delivery. The open findings include the repeatable p95 burst miss, missing executor, keyboard focus loss after queuing a retry and incomplete cross-path timing/correlation. [Release assessment and known defects](../requirements/REQ-012-final-acceptance-report.md)

## 11. Project Outcomes and Achievements

The project delivered the structure of an event-driven advisory workflow: an authorized user can manage monitoring rules, the backend can receive and queue a GitHub event, the worker can assemble pinned inputs, and a reviewer can read a stored result and record a disposition. The project progressed from lifecycle-only records to explicit analysis provenance, commit-specific findings, deterministic checks, and visible incomplete outcomes. Durable retries, recovery, audit controls and notification intents improve the handling of interrupted and repeated work.

The system also establishes a reproducible way to compare review approaches. The pilot captures known outcomes and clean controls, checks schema and grounding, and separates scripted quality measurements from infrastructure runs. Whether context or tool evidence improves actual detection, reduces reviewer effort or provides business value remains open. The original objective of independently validated, emailed findings is only partially realized through the validation contract and mock email workflow. [Proposal, §13](<../../../../../Downloads/project_proposal.pdf>) · [Current acceptance assessment](../requirements/REQ-012-final-acceptance-report.md)

## 12. Limitations and Future Improvements

### 12.1 Current Limitations

- Independent validation lacks an admitted executor. The product can retain AI findings while explicitly exposing unavailable validation.
- Retrieval uses bounded heuristics and excerpts. The attached SRS’s active chunking and embedding/vector retrieval concepts are absent.
- Disposable webhook bursts exceeded the proposed p95 target twice. Paired queue p95 also exceeded the proposed 30 s target. The cause remains open.
- The current retry control has a recorded keyboard focus issue after successful queueing. Some timing and correlation data remain incomplete.
- Retention tooling covers defined review-history data. Approved limits and external data-handling procedures remain outstanding.

### 12.2 Verification Limitations

- Full current hosted GitHub-to-dashboard acceptance, live grant propagation, production routing and schema/role confirmation are outstanding.
- Live-model precision, recall, severity accuracy, injection resistance and cost require an approved model and budget, independent labeling and a separate holdout.
- Validation yield and contradiction handling require actual independent tool output. Isolation controls still require real executor tests.
- Review broker socket-outage testing did not reach its intended phase. Long-run reliability, representative concurrency and recovery objectives remain unverified.
- Real email API acceptance, verified sender configuration and inbox delivery are unverified. The working configuration confirmed by the user uses the mock provider.
- Dashboard-wide accessibility, supported browser/device coverage, monitored reliability, retention policy and external backup or residency claims lack complete evidence.

### 12.3 Future Enhancements

The proposal defers Slack and non-GitHub platforms, automatic code fixes and broader language support. Additional integrations and language-specific tool coverage could be scoped separately after the initial workflow has accepted quality and safety evidence. Recommendations about approving or merging PRs remain advisory under the current product boundary. Automated remediation or merge control would require a distinct scope and governance decision. These future items are separate from closing the original isolated validation, reporting and evaluation requirements.

## 13. Conclusion

ReviewPilot was developed to give GitHub reviewers a consistent first pass over changes from humans and AI agents. Its current implementation demonstrates authenticated repository monitoring, durable asynchronous review, bounded repository-aware AI input, structured results, and human-controlled follow-up. Local infrastructure, regression tests and earlier hosted observations establish the behavior described in their respective scopes.

The evidence supports a functional academic prototype. Release sign-off requires real isolated tool execution, representative live quality and cost evaluation, resolution or formal disposition of the latency findings, current hosted and accessibility acceptance, approved governance controls and real email verification. Human reviewers retain responsibility for acting on each finding and deciding the outcome of the pull request.

## 14. Appendices

### Appendix A — Attached SRS Functional Traceability

Status is scoped to the behavior and evidence named in each row. **V** = Implemented and Verified in the stated scope. **I** = Implemented but Not Fully Verified. **P** = Partially Implemented. **N** = Not Implemented. **B** = Blocked. These 40 rows are unique items from the attached requirements analysis. Consolidated SRS aliases and refined repository clauses are cross-references, with separate totals for the refined baseline.

| Attached ID and requirement | Implementation evidence | Verification evidence and remaining scope | Status |
| --- | --- | --- | --- |
| FR-01 User Authentication | [JWT dependencies](../../backend/app/auth/dependencies.py), [App](../../frontend/src/App.tsx) | Clerk token regressions and historic hosted sign-in, sign-out and protected UI | V |
| FR-02 GitHub Account Connection | [App callback and connection](../../backend/app/github/routes.py) | Local callback and existing hosted connection. Fresh current hosted install unverified. | I |
| FR-03 Repository Selection | [Selection routes](../../backend/app/repositories/routes.py) | Local save/load and authorized list tests. Existing hosted selection reloaded. | V |
| FR-04 Repository Monitoring | [Eligibility](../../backend/app/webhooks/service.py) | Local policy and disposable subscribed event coverage. Earlier hosted event accepted. | V |
| FR-05 PR Event Detection | [Webhook route](../../backend/app/webhooks/routes.py) | Opened, synchronize and reopened contract exercised locally. | V |
| FR-06 Webhook Reception | [Signed endpoint](../../backend/app/webhooks/routes.py) | Contract tests, historical real signed delivery and rejected unsigned request. | V |
| FR-07 PR Data Retrieval | [GitHub REST client](../../backend/app/github/service.py) | Pinned metadata and complete patch checks exercised with mocked upstream. Current hosted independent comparison pending. | I |
| FR-08 Repository Context Retrieval | [Ranked excerpts](../../backend/app/reviews/repository_context.py) | Frozen snapshots and local suite exercised. Live relevance and retrieval gains unknown. | I |
| FR-09 Code Chunking | [Context storage schema](../../backend/app/models/repository.py), [excerpt selection](../../backend/app/reviews/repository_context.py) | Bounded excerpts exercised. Active chunking/index workflow absent. | P |
| FR-10 Semantic Retrieval | [Deterministic ranker](../../backend/app/reviews/repository_context.py) | Context ranker exercised, with no active semantic embeddings or vector query path. The SRS leaves implementation TBD. | P |
| FR-11 AI Pull Request Analysis | [Review processor](../../backend/app/reviews/service.py), [provider](../../backend/app/reviews/provider.py) | Mock boundary and earlier hosted provider traces. Current end-to-end live analysis unverified. | I |
| FR-12 Bug Detection | [Prompt and output schema](../../backend/app/reviews/provider.py) | Scripted controlled matches. Live effectiveness unmeasured. | I |
| FR-13 Security Issue Detection | [Prompt and result handling](../../backend/app/reviews/provider.py) | Scripted controlled matches. Live effectiveness unmeasured. | I |
| FR-14 Missing-Test Detection | [Prompt and result handling](../../backend/app/reviews/provider.py) | Scripted test-gap recall 3/3. Live effectiveness unmeasured. | I |
| FR-15 Finding Category | [Structured results](../../backend/app/reviews/results.py) | Current schema regression and scripted publication checks. | V |
| FR-16 Severity Classification | [Structured results](../../backend/app/reviews/results.py) | Required severity field and rendering verified. Semantic severity accuracy open under FR-39. | V |
| FR-17 Code Location | [Reference rules](../../backend/app/reviews/references.py), [result contract](../../backend/app/reviews/results.py) | Pinned path/range contract and mismatch rejection exercised. | V |
| FR-18 Finding Explanation | [Report contract](../../backend/app/reviews/results.py), [inbox](../../frontend/src/ReviewInbox.tsx) | Required field and component rendering exercised. | V |
| FR-19 Recommended Action | [Report contract](../../backend/app/reviews/results.py), [inbox](../../frontend/src/ReviewInbox.tsx) | Required recommendation and component rendering exercised. | V |
| FR-20 Supporting Evidence | [Results](../../backend/app/reviews/results.py), [validation service](../../backend/app/validation/service.py) | Candidate evidence and synthetic tool output displayed. Actual tool corroboration open under FR-21. | V |
| FR-21 Automated Validation | [Validation service](../../backend/app/validation/service.py), [executor](../../backend/app/validation/executor.py) | Synthetic evidence and fail-closed tests. Actual executor absent. | B |
| FR-22 Unit-Test Validation | [Validation policy](../../backend/app/validation/policy.py) | The tool policy covers two Python analysis checks and has no reviewed-repository unit-test runner. | N |
| FR-23 Integration-Test Validation | [Validation policy](../../backend/app/validation/policy.py) | No active reviewed-repository integration-test runner identified. The initial SRS lists this where appropriate. | N |
| FR-24 Linting | [Tool policy and adapters](../../backend/app/validation/) | Mock replies and pinned policy. Lint execution on reviewed code blocked. | B |
| FR-25 Static / Security Analysis | [Tool policy and adapters](../../backend/app/validation/) | Mock normalization and correlation. Real tool runs blocked. | B |
| FR-26 Confidence Classification | [Results](../../backend/app/reviews/results.py), [validation service](../../backend/app/validation/service.py) | Model confidence and evidence labels covered. Actual tool-derived confidence evidence unverified. | I |
| FR-27 Structured Report Generation | [Results](../../backend/app/reviews/results.py), [tasks](../../backend/app/reviews/tasks.py) | Current contract cases and historical report display. | V |
| FR-28 Report Persistence | [Tasks](../../backend/app/reviews/tasks.py), [models](../../backend/app/models/review.py) | Disposable persisted reviews and earlier hosted reload evidence. | V |
| FR-29 Dashboard Report Viewing | [ReviewInbox](../../frontend/src/ReviewInbox.tsx) | Component tests and earlier hosted display with protected-account access. | V |
| FR-30 Email Report Delivery | [Outbox and providers](../../backend/app/notifications/) | User-confirmed mock and durable dispatch evidence. Real API acceptance and mailbox receipt unverified. | I |
| FR-31 Review History | [History API and versioning](../../backend/app/reviews/routes.py), [history UI](../../frontend/src/ReviewHistory.tsx) | Local scope, versions and component regressions. | V |
| FR-32 Review Status | [Status enum](../../backend/app/models/common.py), [inbox](../../frontend/src/ReviewInbox.tsx) | Local lifecycle statuses plus historical hosted and current synthetic UI observations. | V |
| FR-33 Email Settings | [Preference API](../../backend/app/notifications/routes.py), [Settings UI](../../frontend/src/NotificationSettings.tsx) | Local controls and preference checks exercised independently of live delivery. | V |
| FR-34 Monitoring Settings | [Monitoring API](../../backend/app/repositories/routes.py), [MonitoringPolicy](../../frontend/src/MonitoringPolicy.tsx) | Local save and filtering behavior exercised. | V |
| FR-35 Background Processing | [Celery application](../../backend/app/celery_app.py), [tasks](../../backend/app/reviews/tasks.py) | Disposable workers with no dashboard and historical real task. | V |
| FR-36 Human Review Decision | [Decision API](../../backend/app/reviews/routes.py), [review UI](../../frontend/src/ReviewInbox.tsx) | Advisory and disposition controls exercised locally. Human retains GitHub approval/merge authority. | V |
| FR-37 AI Activity Logging | [Governance audit](../../backend/app/governance/audit.py), [processing service](../../backend/app/reviews/service.py) | Controlled worker and audit events exercised. Complete hosted collection and correlation pending. | I |
| FR-38 Controlled Evaluation | [Pilot protocol](../evaluation/REQ-012/protocol.md), [scorecard](../evaluation/REQ-012/scorecard.json) | Frozen labeled fixture and clean cases run offline. Independent adjudication and holdout are broader acceptance gates. | V |
| FR-39 Evaluation Metrics | [Scoring](../../backend/evaluation/scoring.py), [scorecard](../evaluation/REQ-012/scorecard.json) | Offline detection and false alarms measured. Independent severity accuracy, human acceptance, and live quality absent. | P |
| FR-40 Approach Comparison | [Four-mode protocol](../evaluation/REQ-012/protocol.md), [comparison code](../../backend/evaluation/comparison.py) | Scripted equivalent cases compared. Actual tool and live-model incremental benefit unmeasured. | P |

Of the 40 rows above, 21 are implemented and verified within the stated scope, 10 are implemented but not fully verified, four are partially implemented, two are not implemented, and three are blocked. The refined baseline has seven implemented but not fully verified clauses and one blocked clause. Its acceptance outcomes are one passed in tested scope, seven partially passed and one blocked.

The attached consolidated functional baseline crosswalk is below. For a grouped alias, the individual evidence and status remain with its source rows.

| Consolidated requirement | Attached analysis FR |
| --- | --- |
| SRS-FR-01–03 | FR-01, FR-02, FR-03, respectively |
| SRS-FR-04–08 | FR-04/05, FR-06 plus NFR-04, FR-07, FR-08/09/10, FR-11, respectively |
| SRS-FR-09–13 | FR-12, FR-13, FR-14, FR-15–19, FR-20, respectively |
| SRS-FR-14–18 | FR-21, FR-22–25, FR-27, FR-28/31, FR-29, respectively |
| SRS-FR-19–23 | FR-32, FR-34, FR-33, FR-30, FR-35, respectively |
| SRS-NFR-01–07 | Attached NFR-01, NFR-03, NFR-02, NFR-04, NFR-05, NFR-06, NFR-07, respectively |
| SRS-SCOPE-01–08 | GitHub, PR trigger, primary language, three initial categories, context, validation, dashboard/email, and exclusions. See §2.6 and §3.2. |
| SRS-EV-01–03 | FR-38, FR-39, FR-40, respectively |

### Appendix B — Evidence Index and Reading Guide

| Source | What it supports |
| --- | --- |
| [Supplied proposal](<../../../../../Downloads/project_proposal.pdf>) | Original problem, stakeholders, intended workflow, candidate technologies and MVP objectives |
| [Supplied Requirements Analysis and Initial SRS](<../../../../../Downloads/AI_Code_Review_Assistant_Requirements_Analysis%20(1).pdf>) | Original attached FR/NFR identifiers, business rules, inferences and consolidated SRS |
| [Repository refined requirements PDF](../project_requirements.pdf) | Repository baseline, revised requirements, pilot and acceptance criteria |
| [Backend app](../../backend/app/), [frontend source](../../frontend/src/), [Alembic](../../backend/alembic/versions/) | Implemented behavior and persisted schema |
| [REQ-001 analysis](../requirements/REQ-001-gap-analysis.md), [backlog](../requirements/REQ-001-implementation-backlog.md), [traceability](../requirements/REQ-001-traceability-matrix.md) | Baseline decomposition and development history |
| [Requirements reports](../requirements/), [security reports](../security/) | Development decisions, targeted regressions and scope limits |
| [Test documentation](../testing/), [REQ-012 evidence](../evaluation/REQ-012/), [acceptance report](../requirements/REQ-012-final-acceptance-report.md) | Historical observations, actual runner outcomes, scoring and release assessment |

The attached PDFs stay at their supplied locations. Their relative document links resolve in this workspace. The repository refined PDF and repository evidence are available from the project tree.

### Appendix C — Technical Terms

| Term | Meaning in ReviewPilot |
| --- | --- |
| Pinned snapshot | Immutable Git base and head commits used to anchor source context and findings |
| Provenance | Metadata linking a result to its analyzed snapshot, model/output contract and available context |
| Idempotency | Safe handling of repeated webhook, queue or retry requests for the same logical operation |
| Transactional outbox | Persisted delivery intent picked up independently of the review transaction’s external email side effects |
| Partial | An analysis outcome with available results and an incomplete required stage under the current workflow |
| Holdout | A separate evaluation set kept out of prompt tuning and threshold calibration |

### Appendix D — API and Data Ownership

| API area | Responsibility | Primary persisted data |
| --- | --- | --- |
| `/api/github` and `/api/repositories` | Connection, callback, discovery, selection and policy | User, authorization state, connection, repository, monitoring subscription |
| `/api/webhooks/github` | Signed ingestion and asynchronous admission | Delivery receipt, PR metadata, queued review attempt |
| `/api/reviews` | Inbox, history, report, version navigation, decision, export and retry | Review version and attempt, findings, validation evidence, disposition history |
| `/api/governance` | Protected retention visibility, deletion preview and audit reads | Policy revision, review hold or purge state, audit events |
| `/api/notification-preferences` | Read and update per-user outcome settings | Notification preference, delivery intents maintained by review and notification tasks |
| `/health` | Application reachability | Health response independent of review workflow acceptance |

[FastAPI entry point](../../backend/app/main.py) · [Database models](../../backend/app/models/) · [Alembic history](../../backend/alembic/versions/)
