# REQ-001 ReviewPilot Requirements Gap Analysis

## Executive summary

ReviewPilot has a working, locally tested path from a signed pull-request event to an authorized dashboard report. It queues a review for an immutable head, retrieves a bounded multi-file diff, screens inputs and outputs, validates structured AI findings and persists the result atomically. The original specification calls for approved repository-aware context, independent tool evidence, a human disposition workflow and measured review quality. Those capabilities remain incomplete or absent.

Of 25 original top-level requirements and acceptance criteria, **2 are implemented and verified**, both acceptance criteria. Seven of eight functional requirements are partial, automated validation is missing, and all eight nonfunctional requirements are partial. Narrower verified capabilities are visible in the [traceability matrix](REQ-001-traceability-matrix.md). Hosted readiness and model quality remain unverified.

## Assessment scope and source documents

- Baseline `79027ca`, initially clean working tree. No applicable `AGENTS.md` found. The change since SEC-005's assessed `15e4912` adds only the regression report.
- Primary source is the tracked [Project Requirements PDF](../project_requirements.pdf), §§2 and 4–9. The workspace copy in the adjacent AI code review assistant project is byte-identical (SHA-256 `af03c030faa74bc29178a65ddf3edde494cfc5120307bea98f09b8b506555052`). The original PDF identifies eight FRs, eight NFRs and nine acceptance criteria. The prompt framework in §6 is recommended guidance. The §7.7 numerical release gates are proposals pending agreement. The §8 pilot is a written case design. The brief's additional checks are included as subordinate evidence and do not expand the top-level denominator.
- Reviewed the [root README](../../README.md), [backend README](../../backend/README.md), [frontend README](../../frontend/README.md), [architecture](../architecture.md) and [review processing](../review-processing.md). The root README describes the obsolete scaffold. Older notes describe installation-token access, a shorter migration chain and absent queue recovery. Current access code, migration 0008 and the SEC reports govern those conclusions.
- Reviewed [SEC-001](../security/SEC-001-security-assessment.md), [SEC-002](../security/SEC-002-implementation-report.md), [SEC-003](../security/SEC-003-implementation-report.md), [SEC-004](../security/SEC-004-implementation-report.md) and [SEC-005](../security/SEC-005-security-regression-report.md). SEC-002 adds live grant and revocation checks, SEC-003 screens AI data and report reads, and SEC-004 adds bounded intake, durable deduplication, installation-scoped paid admission and recovery.
- Verification uses static source and test assertion inspection, the recorded [Stage 2](../testing/test_report.md) and [browser](../testing/browser_test_report.md) evidence, and the [SEC-005 regression](../security/SEC-005-security-regression-report.md). SEC-005 recorded 433 backend and 30 frontend passes, plus a successful production build. Five skips covered three PostgreSQL races and two real-process PostgreSQL/Redis performance workloads. Most successful workflow assertions use SQLite, mocked external HTTP/publication, direct/eager tasks or frontend VM/server rendering. Earlier browser results are historical. No suite or external service was run for this assessment.

## Current architecture

Clerk session JWTs protect FastAPI user routes. GitHub App setup binds OAuth state to the signed-in user and checks personal ownership or organization admin membership. User credentials are encrypted and current repository access is checked against GitHub. User-scoped monitoring subscriptions govern admission and report access, with shared PR review storage. Signed PR and installation events drive durable PostgreSQL writes. Celery/Redis dispatches committed jobs and Beat sweeps stored queued or abandoned work. The worker claims the row, fetches a GitHub comparison pinned to full SHAs, screens text, requests strict OpenAI Responses JSON and stores findings with analysis provenance. React polls a protected API and distinguishes actual analysis, valid empty results, failed jobs and historical completions with unavailable analysis.

SQLAlchemy/Alembic revisions 0001–0008 cover identity, repositories, reviews, findings, nullable provenance, encrypted user credentials, revocation records, durable delivery IDs, paid attempts and dispatch leases. The chunk, validation and email tables have schema coverage. Their corresponding product workflows are absent. Pages has a checked-in HTTPS proxy to Render, and a Vercel rewrite also remains in the repository. Neon, Redis, Cloudflare, Render, Clerk, GitHub and OpenAI deployment settings and availability were outside the assessment. [Configuration](../../backend/app/config.py) · [Pages proxy](../../frontend/functions/api/%5B%5Bpath%5D%5D.js) · [Migrations](../../backend/alembic/versions)

## Functional requirements assessment

| ID | Assessment |
| --- | --- |
| FR-01 | GitHub App authorization and discovery are wired to the UI. Selection replacement enables/disables each user's monitoring. Removing one subscription preserves other eligible subscribers. Disconnect clears credentials and selections locally and preserves history; deletion, suspension and repository access changes have dedicated handling. Branch/language are displayed metadata with no policy controls. Hosted redirects and actual App permissions need verification. |
| FR-02 | Opened, synchronize and reopened create commit-specific jobs. HMAC uses the exact bounded request body. Unsupported or unmonitored deliveries are ignored. Receipt IDs and PR/head keys deduplicate, and publishing follows commit. The 202 path waits on database and broker operations. Representative acknowledgment latency and PostgreSQL uniqueness races remain unverified. |
| FR-03 | The worker obtains full base/head SHAs and complete patches for changed files, then rechecks the PR snapshot. Diff hunks include nearby lines. It does no additional source, guidance, test or dependency retrieval or relevance ranking. It supports at most 40 files and 80,000 serialized UTF-8 bytes, with additional PR/comparison response and text limits. Binary, patchless or incomplete changes fail; bounds are fixed and the output token cap does not establish an input token budget. |
| FR-04 | The prompt explicitly targets correctness/security and can produce other categories as free text. Reliability and test adequacy lack explicit instructions and scored evidence. Each finding requires category, High/Medium/Low severity, confidence, changed path and inclusive new-side range, explanation and action. Separate evidence and impact fields are absent. Validation checks location and schema, with semantic support left to human review. |
| FR-05 | No reviewed-PR tools execute. The validation model can associate records with the same review/finding, but the app has no isolated runner, tool policy, evidence correlation or four-way finding status. Secret screening protects AI egress independently of finding validation. |
| FR-06 | A summary, findings and actions persist and display through the inbox. Backend sort is file/line/ID. UI displays severity, path/range, explanation and recommendation. API category and confidence are unused in the finding view. Evidence, validation results, severity-first prioritization and email distribution are absent. |
| FR-07 | A new SHA can get a new run and the inbox shows commit/status. No supersession/current indicator or finding identity across versions. Recent history caps at 100 and lacks search, filters, pagination and export. No acknowledgment, dismissal rationale or authorized final disposition. No autonomous PR approve/reject/merge path identified. |
| FR-08 | Controlled terminal errors cover authorization, screening, quota, provider, context, output and persistence. The API hides legacy content without provenance. Beat republishes expired queued leases and marks stale Running rows Failed; paid attempts are not replayed. There is no transient stage retry policy, Partial status or proactive failure notification. Several messages suggest requesting a new review, while the API has no explicit rerun operation. |

## Nonfunctional requirements assessment

| ID | Assessment |
| --- | --- |
| NFR-001 | Clerk, GitHub owner/org-admin connect checks, live caller-scoped grants, HMAC and encrypted user credentials have local evidence. The application's stored role lacks an enforcement policy. Deployed App permissions, database/broker TLS and data encryption at rest need verification. Receipts and logs leave gaps in immutable actor/action history. The pre-AI access check precedes screened/contended quota admission, leaving a check-to-use window. |
| NFR-002 | Trusted instructions and untrusted context are separate. Screening protects outbound, persisted and displayed report text. Model requests have no tools and grant decisions stay in application code. Injection resistance is unmeasured. Tool-call auditing and reviewer dispositions are open. |
| NFR-003 | Bounded private diffs and PR metadata reach OpenAI after pattern screening. `store=false` is set, and report reads enforce live grants, no-store and read-time screening. Provider training/retention/residency commitments need configuration and contract evidence. Configurable retention, deletion and residency controls are absent. |
| NFR-004 | Asynchronous analysis separates response from work. Stage 2 proposed acknowledgment p95/p99 of 1/3 seconds and Running-to-Completed p95 of 5 seconds per size class in synthetic workloads. Real workloads were blocked and queue-start target unspecified. Recorded local byte/file boundary durations do not estimate hosted latency or capacity. |
| NFR-005 | Queue, durable leases, one claim, per-installation fixed-window paid attempt/concurrency controls and bounded recovery exist. Cross-installation and intake rate limits, broad backpressure, dead letters and reconciliation of GitHub events that never reach storage are absent. Real prefork, broker and PostgreSQL concurrency remain unverified. |
| NFR-006 | Timestamps, model/commit provenance and attempt counts provide raw inputs. No executable labeled pilot or holdout, TP/FP/FN/TN adjudication, accuracy, precision, recall, FPR, FDR, F1, missed-issue rate, validation yield, real cost or reviewer acceptance/dismissal metrics. No systematic model/prompt comparison. |
| NFR-007 | Responsive styles, native details/buttons, status text, severity labels and errors exist. Link opens the PR rather than a pinned code region. Search, keyboard/assistive technology verification and correction of observed mobile issues remain open. |
| NFR-008 | Worker failures, some webhook outcomes, quota/recovery events and sanitized diagnostics are logged. Model/response and snapshot provenance persist. Timing fields and attempt records exist, but no correlated latency/usage/cost/validator/version telemetry, complete event logging or audit stream. Hosted log and trace redaction remains unverified. |

## Acceptance criteria assessment

AC-001 (one authorized job and delivery receipt) and AC-007 (access-gated report/history reads) have sufficient direct offline evidence. AC-002 is partial because some ignored outcomes return a reason without logging it. AC-003 lacks a current-version indicator. AC-004 lacks separate evidence and impact. AC-005 lacks independent validation and visible contradictory results. AC-006 has safe failure but lacks policy-driven retries and partial outcomes. AC-008 lacks explicit report advisory labeling and recorded reviewer dispositions. AC-009 depends on agreed gates, an adjudicated dataset, four operational evaluation modes and a runnable measurement environment. See the [matrix](REQ-001-traceability-matrix.md) for code and test evidence, including negative cases.

## Verified implemented capabilities

Local evidence supports authenticated scoping, repository selection, signed bounded event intake, durable delivery/semantic deduplication, commit-before-publish handoff, pinned diff retrieval, location-checked analysis, report persistence, safe report rendering, screening and fresh-read authorization. Quota/recovery logic also has isolated database tests. The [SEC-005 test matrix](../security/SEC-005-security-regression-report.md#5-security-regression-test-matrix) documents which concurrent and external behaviors are still open.

## Partially implemented capabilities

Current implementation covers the core diff-review pipeline plus basic reporting and history, without the full context, field contract, report prioritization, versioning, retry, performance or governance scope. Backend category/confidence are available to the client but undisplayed. Worker timestamps, analysis provenance and attempt metadata are internal and have no user-facing history/quality views. Backend validation and email models do not support a runnable feature.

## Missing capabilities

Missing runtime paths include branch/language configuration, authorized repository-aware retrieval, isolated deterministic validation, email, report export, user dispositions, partial status, immutable audit history, configurable content retention/deletion and the controlled comparative quality evaluation. The product also lacks a searchable history and pinned evidence deep links.

## Requirements coverage metrics

| Scope | Total | Implemented and Verified | Implemented — Verification Needed | Partially Implemented | Not Implemented | Blocked | Not Assessable |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Original FR parents | 8 | 0 | 0 | 7 | 1 | 0 | 0 |
| Original NFR parents | 8 | 0 | 0 | 8 | 0 | 0 | 0 |
| Original acceptance criteria | 9 | 2 | 0 | 4 | 2 | 1 | 0 |
| Combined original items | 25 | 2 | 0 | 19 | 3 | 1 | 0 |
| FR children, diagnostic only | 28 | 9 | 3 | 8 | 8 | 0 | 0 |
| NFR children, diagnostic only | 18 | 3 | 0 | 10 | 3 | 2 | 0 |

Strict verified coverage is 2 ÷ 25 = **8%** across original parent requirements and criteria. By group it is 0/8 FRs, 0/8 NFRs and 2/9 ACs. This measures complete original items, with zero credit for partial implementations. Children are diagnostic, and combining their counts with parent counts would double count scope.

## Key technical dependencies

- Hosted workflow depends on matching Clerk frontend/API settings, authorized GitHub App permissions and callback/webhook configuration, a shared GitHub user token encryption key, PostgreSQL through migration 0008, TLS/private Redis, coordinated API and prefork workers, one Beat scheduler, the Pages proxy origin and a configured OpenAI model that supports strict structured outputs.
- Retrieval needs immutable snapshots, live permissions, secure context budgets and evidence provenance. Validation needs a separately isolated, policy-controlled execution environment and a finding-level correlation contract.
- Email needs an approved provider and recipient policy. Data governance needs agreed retention/deletion and provider residency/training settings. Quality acceptance needs an approved dataset, reviewers, thresholds, repeatable experiment setup and metrics capture.

## Major risks and assumptions

A grant can change between verification and provider egress. Local screening is pattern-based. A safe failure avoids a misleading report, but moved heads, oversized contexts, authorization loss, quota exhaustion and provider outages can leave users with no result. PostgreSQL migration/backfill and worker recovery behavior have not been verified against disposable real services. Historical rows without provenance must remain visibly unverified. Proposed quality gates of precision ≥85%, recall ≥80% and fewer than 0.5 false findings per PR with no high-severity recall regression are recommendations in the PDF. Requirements leave queue/start SLOs, validator allowlist, branch/language matching semantics and retention/residency policy to be agreed.

## Final assessment

The next implementation task should make the specified controlled PR pilot executable and capture a reproducible diff-only baseline. It can use the existing review path immediately and makes later retrieval and validation improvements measurable. In parallel, verify the existing operational foundation before hosted rollout. The [prioritized backlog](REQ-001-implementation-backlog.md) sequences the remaining original scope and supporting verification.
