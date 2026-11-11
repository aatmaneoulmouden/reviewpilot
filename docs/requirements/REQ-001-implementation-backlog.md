# REQ-001 Prioritized Implementation Backlog

The sequence uses the [original requirements](../project_requirements.pdf) and the [traceability matrix](REQ-001-traceability-matrix.md). IDs are provisional and ordered by prerequisites. All numbered tasks cover original scope or verification needed to establish it. Optional extensions are listed separately. Estimates are relative implementation complexity.

## Phase 1 · Establish the baseline and verify existing controls

### REQ-002 · Build the controlled PR pilot and run the diff-only baseline

- **Priority and complexity** — Critical, Medium.
- **Related requirements** — FR-03, FR-04, NFR-002, NFR-006, AC-009.
- **Current state and gap** — The diff-only worker exists. PDF §§7–8 specify 25 pilot cases and an evaluation method. No executable versioned benchmark, holdout, adjudication or scored baseline was identified.
- **Scope** — Build the pilot in a disposable synthetic repository, with ground truth held separately. Freeze the dataset, holdout, model and prompt versions, matching rules and repeated-run protocol. Arrange two independent reviewers and a third adjudicator. Capture diff-only findings, schema compliance, injection-resistance outcomes, timing and measured or explicitly estimated cost. This needs evaluator tooling and artifacts. It can use the current API/worker and requires no product UI or database migration.
- **Dependencies** — Existing diff-only path, reviewers, approved synthetic fixtures and an approved model/project for controlled evaluation.
- **Acceptance criteria** — All 25 defined pilot cases are reproducible, with 18 seeded defects, three test gaps and four clean controls. Labels are unavailable to the review path. Baseline results link to fixed versions and include agreement/adjudication and finding-level counts. Record proposed release gates and obtain agreement before comparing subsequent modes.
- **Suggested tests** — Fixture manifest integrity, no label leakage, matching/de-duplication unit checks and end-to-end scoring on known evaluator inputs.

### REQ-003 · Verify real-service security, recovery and performance

- **Priority and complexity** — Critical, Large.
- **Related requirements** — FR-01.1, FR-02.4, FR-08.3, NFR-001, NFR-003.2, NFR-004, NFR-005, AC-001, AC-007.
- **Current state and gap** — SEC-005 recorded 463 offline passes. Real PostgreSQL races, Redis and prefork/Beat behavior, live migration, hosted identity and transport remain open. The grant-to-egress timing policy also needs verification.
- **Scope** — Provision disposable PostgreSQL/Redis and nonproduction Clerk, GitHub App, Pages/Render equivalents and synthetic PRs. Rehearse migration through 0008 on representative legacy data. Verify least-privilege grants, TLS/storage controls, optional Clerk client binding, key rotation expectations and provider training/retention/residency settings. Exercise the frontend through real sign-in, authorization, revocation and report rendering. Define acknowledgment, start and completion SLOs by size and measure queue wait separately. Review admission timing under grant changes and enforce the agreed policy in the worker.
- **Dependencies** — Disposable services, approved configuration and synthetic repos. Can run in parallel with REQ-002. Hosted rollout depends on its results.
- **Acceptance criteria** — Document real service and migration results, pass agreed race and failure tests, validate scoped hosted reads and deterministic authorization at the agreed egress boundary, and report size-band percentiles against approved targets.
- **Suggested tests** — Existing PostgreSQL races and PT-001/PT-002, independent-session authorization timing, worker termination/Beat recovery, broker outage/restart, hosted Clerk/GitHub synthetic browser flow, and migrated history/provenance checks.

## Phase 2 · Improve review intelligence and contract

### REQ-004 · Retrieve approved repository context at the reviewed snapshot

- **Priority and complexity** — High, Large.
- **Related requirements** — FR-03, NFR-002, NFR-003, NFR-006, AC-009.
- **Current state and gap** — Pinned complete diffs and bounds exist. No approved source/config/dependency fetch or relevance ranking.
- **Scope** — Add access-aware selection and ranking for source, guidance, test and dependency context. Fetch approved paths at immutable refs, track provenance, and enforce configurable file types, sizes and token budgets before screened AI egress. Maintain a diff-only mode for comparison. Reuse chunk storage only if required for the selected retrieval design. Present context scope in the report.
- **Dependencies** — REQ-002 baseline and the grant/egress policy from REQ-003.
- **Acceptance criteria** — A context-dependent pilot case receives relevant immutable evidence, an unauthorized case cannot fetch or send it, and every included item fits approved type, size and token policies. Prove freshness and baseline comparability.
- **Suggested tests** — Ranking, quotas/bounds, renamed/moved refs, access revocation and untrusted source screening. Compare pinned context to diff-only on the same pilot.

### REQ-005 · Complete the finding and report contract

- **Priority and complexity** — High, Medium.
- **Related requirements** — FR-04, FR-06.1–06.2, NFR-007, AC-004, AC-008.
- **Current state and gap** — Strict schema, valid changed locations, summary and persistence exist. Evidence/impact absent, prompt objectives incomplete and frontend omits category/confidence.
- **Scope** — Version prompt and schema, add explicit review objectives for reliability and test adequacy, require separate evidence/impact and enforce reference integrity. Update ORM, migration, API and UI for evidence, impact, category, confidence, pinned code links, severity ordering and explicit advisory language. Preserve truthful legacy rendering.
- **Dependencies** — REQ-002 for comparison. Final provenance integration uses REQ-004.
- **Acceptance criteria** — New findings satisfy the required field contract and link to supported immutable locations. UI shows the new fields, prioritized ordering and advisory notice. Legacy/zero-finding/failed responses stay distinguishable.
- **Suggested tests** — Invalid references and missing fields, safe rendering, migration compatibility, prioritization and keyboard navigation to evidence links.

## Phase 3 · Independent validation and reliable execution

### REQ-006 · Run isolated validation and report tool evidence

- **Priority and complexity** — High, Large.
- **Related requirements** — FR-05, FR-06.2, NFR-002, NFR-008, AC-005, AC-006.
- **Current state and gap** — ValidationResult has a same-review finding constraint. No external PR validation runtime, tool telemetry or finding outcome mapping.
- **Scope** — Introduce policy-controlled isolated execution for applicable lint, static/security and test tools, with no application credentials, least privilege and bounded resource/time policies. Persist sanitized result/provenance with versioned evidence mapping and separate finding-level status. Show supporting and contradictory evidence in the API/UI. Preserve the raw model confidence separately from any evidence-backed confidence decision.
- **Dependencies** — REQ-003 isolation policy, REQ-004 snapshots, REQ-005 schema and evidence.
- **Acceptance criteria** — Approved tools run on the pinned snapshot. Unavailable or irrelevant tools yield the correct unvalidated/not-applicable status. Contradictions are visible and confidence cannot increase without recorded evidence.
- **Suggested tests** — Tool selection and mapping, resource isolation, timeout and no-secret boundaries, evidence matching, cross-review rejection and contradiction rendering.

### REQ-007 · Implement stage retry, partial outcomes and reconciliation

- **Priority and complexity** — High, Large.
- **Related requirements** — FR-02, FR-08, NFR-005, NFR-008, AC-002, AC-003, AC-006.
- **Current state and gap** — Dispatch lease, duplicate claim protection, installation budgets and stale failure exist. No stage retry/backoff, partial state, dead-letter workflow or upstream reconciliation.
- **Scope** — Classify transient/permanent failures. Add bounded backoff for eligible stages and durable dead-letter diagnostics. Preserve paid attempt idempotency under ambiguous provider results. Reconcile missed upstream events under current grants and add intake/backpressure controls and outcome logs. Evolve state/API/UI to show Partial with explicit unavailable sections and controlled recovery actions. Leave user notification delivery to REQ-011.
- **Dependencies** — REQ-003 service evidence and REQ-006 validator outcomes for complete integration.
- **Acceptance criteria** — Eligible faults retry with bounded policy. Terminal/ambiguous paid failures never silently replay. An exhausted job and a missed event are recoverable under authorization. Every AC-002 branch logs a bounded reason. Partial output clearly identifies missing work.
- **Suggested tests** — Stage error matrix, replay and timeout races, dead-letter replay authorization, missed-event recovery and UI partial/terminal distinction.

## Phase 4 · Review administration and reporting

### REQ-008 · Add review versions, searchable history and human dispositions

- **Priority and complexity** — High, Large.
- **Related requirements** — FR-07, NFR-006, NFR-007, NFR-008, AC-003, AC-007, AC-008.
- **Current state and gap** — Commit-specific inbox entries and recent history exist. No version relationship, search, export or actor disposition.
- **Scope** — Define current/superseded semantics and stable finding identity. Add authorized pagination, filters/search and exports. Record actor, timestamp, acknowledgment, dismissal rationale, escalation and final disposition with append-only history. Add inbox controls and keep authorization on all reads, writes and exports.
- **Dependencies** — REQ-005 field contract. Coordinate status/version handling with REQ-007.
- **Acceptance criteria** — Updates identify the current review, prior runs remain traceable, repeated delivery leaves one version, and authorized dispositions/exports reflect scoped history. Unauthorized requests cannot access or mutate any result. No PR merge or approval action is introduced.
- **Suggested tests** — Concurrent version ordering, stable finding identity, reviewer/tenant permissions, required rationale, export redaction, browser search and keyboard/assistive technology checks.

### REQ-009 · Configure branch and language monitoring policies

- **Priority and complexity** — Medium, Medium.
- **Related requirements** — FR-01, FR-02, NFR-001, AC-001, AC-002.
- **Current state and gap** — Per-user monitoring and branch/language metadata exist. No selectable/enforced rules or explicit application RBAC policy.
- **Scope** — Agree eligible branch/language semantics and administrator authorization. Add persisted policy to subscriptions or repositories according to agreed ownership, authenticated settings controls and enforcement at ingestion/analysis. Preserve existing monitoring defaults and account for shared subscriptions.
- **Dependencies** — Existing selection/authorization. Coordinate admission with REQ-007 and any language-based tool policy with REQ-006. Can be delivered independently of REQ-008.
- **Acceptance criteria** — Only eligible configured branches and languages trigger work, scoped peers retain intended behavior, and unauthorized users cannot change settings.
- **Suggested tests** — Default/migration behavior, multi-language PRs, settings authorization, overlapping subscription policies and no-op webhook behavior.

### REQ-010 · Enforce data governance and immutable audit history

- **Priority and complexity** — High, Large.
- **Related requirements** — NFR-001, NFR-002, NFR-003, NFR-008, AC-007, AC-008.
- **Current state and gap** — Current grants and screening guard reads, and disconnect retains historical reports. No configurable purge, residency control or immutable audit trail.
- **Scope** — Agree retention, deletion and residency policies including provider commitments and data classification. Implement authorized configuration and deletion for review, context and dependent artifacts, with safe audit metadata. Add immutable or independently protected audit history for permission, configuration, tool and disposition events. Verify hosted encryption, log exclusion and relevant infrastructure controls.
- **Dependencies** — REQ-003 configuration evidence. Policy design can start immediately. Integrate final retention/audit behavior with REQ-004, REQ-006 and REQ-008 before enabling REQ-011.
- **Acceptance criteria** — Approved retention and deletion apply across dependent records, affected views and exports respect deletion, a member cannot rewrite audit history, and deployment evidence documents approved data locations and provider use.
- **Suggested tests** — Scoped deletion, retention schedule, referential integrity, revocation/history denial, immutable audit permissions and sensitive log/trace exclusion.

### REQ-011 · Deliver reports and failure notifications

- **Priority and complexity** — Medium, Medium.
- **Related requirements** — FR-06.3, FR-08.4, NFR-003, AC-007, AC-008.
- **Current state and gap** — EmailNotification persists bookkeeping fields. No sender or recipient workflow.
- **Scope** — Add approved provider integration, recipient preferences and independent idempotent delivery jobs. Recheck grants at send time. Agree permitted report content for private repos, with authorization-gated report links and no uncontrolled sensitive text in diagnostics. Surface delivery status and failure notification preferences.
- **Dependencies** — REQ-005 report contract, REQ-007 failure policy, REQ-008 report access and REQ-010 content governance decisions.
- **Acceptance criteria** — An eligible recipient receives a structured report or authorized report link and a useful failure notice. Retries avoid duplicates, revoked recipients receive no protected data, and provider failure does not invalidate a completed analysis.
- **Suggested tests** — Mock provider, delivery deduplication, authorization change before send, private-content template and report status independence.

## Phase 5 · Measure quality and complete acceptance

### REQ-012 · Instrument cost, latency and review quality and run comparative acceptance

- **Priority and complexity** — High, Large.
- **Related requirements** — NFR-002, NFR-004, NFR-006, NFR-007, NFR-008, AC-009 and regression of AC-001–008.
- **Current state and gap** — Review timestamps, provenance and attempt counts exist. Quality, actual cost, tool validation yield, review-version telemetry and release gates remain open.
- **Scope** — Correlate safe webhook/queue/review/model/tool/version events and instrument queue-to-start and completion by PR size, provider usage and cost per review. Run diff-only, retrieval, validation and combined experiments on the same frozen data with repeat runs and a separate holdout. Adjudicate matches and report TP/FP/FN/TN, precision, recall, FPR, FDR, F1, missed issues, high-severity recall, validation yield, acceptance/dismissal, schema compliance, injection resistance, burden, latency and cost. Report macro/micro aggregates, meaningful segments and uncertainty. Add release gates and regression checks for model, prompt, retrieval and tool changes.
- **Dependencies** — REQ-002–008 and REQ-010 for comparative quality and safe telemetry. Full release acceptance also requires REQ-009 and REQ-011.
- **Acceptance criteria** — Reproducible segmented scorecard quantifies both incremental changes, validates agreed performance and quality gates, and records failures or uncertainty explicitly. Run protected browser, accessibility and negative/failure acceptance scenarios for the final flow.
- **Suggested tests** — Metric formulas and zero denominators, reproducible scorecard, telemetry redaction, synthetic cost accounting, real-service load and complete acceptance regression.

## Recommended first implementation task and sequence

Start **REQ-002**. The current worker can establish the baseline before retrieval and validation change, and the original PDF explicitly recommends building the labeled pilot first. Start REQ-003 in parallel to resolve release dependencies. Then deliver retrieval and the finding contract, followed by isolated validation and recovery. Build versioning and reviewer controls, branch/language policy and governance. Finalize governance before enabling email. Close comparative evaluation and full acceptance last.

## Optional extensions

Embedding/vector infrastructure, a dedicated operator rerun endpoint, and GitHub comment publication are optional unless required by later scope decisions. The mandatory retrieval requirement can be met by ranked retrieval without committing to embeddings. An operator rerun endpoint is one possible recovery interface under REQ-007. Automatic PR approvals, rejections and code changes remain out of the original scope.
