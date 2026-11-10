# SEC-003 — AI data protection and secret screening

## 1. Executive summary

SEC-F002 allowed supported secrets in pull-request descriptions and diffs to reach OpenAI and to be repeated in stored review reports. A local, reusable scanner now redacts recognizable credentials at the sole OpenAI request boundary, screens validated provider output, checks the complete outcome again before persistence, and screens authorized inbox responses, including historical reports. Failures stop transmission, storage, or display at the affected boundary. No external scanning service, dependency, migration, frontend change, or production operation was introduced.

**SEC-F002 status: Resolved for the SEC-003 pattern-based input/output screening scope.** This is defense in depth, not a guarantee of confidentiality. Private source code and undetected sensitive information can still reach the configured AI provider. Broader private-code egress policy, provider configuration, and historical incident remediation remain operational considerations.

## 2. Root cause and verified architecture

Preparation included the root and backend READMEs, `docs/architecture.md`, `docs/review-processing.md`, SEC-001, SEC-002, relevant models, worker/provider/API code, GitHub retrieval, webhook publication, and existing tests. No `AGENTS.md` exists in this repository or its applicable ancestor directories. The root README describes an obsolete scaffold; implementation decisions follow the actual source.

| Location | Verified behavior before this change |
| --- | --- |
| `backend/app/github/service.py`, `GitHubService.review_context` | Fetches bounded PR metadata and a base/head comparison using current user authorization; checks repository identity and pinned commit/base. |
| `backend/app/reviews/service.py`, `build_context` | Serializes PR title/body, commit/base SHA, file path/status, and full unified patches. Added, deleted, and unchanged hunk lines, including comments, all enter the context. No screening existed. |
| `backend/app/reviews/provider.py`, `request_review` | The only OpenAI invocation sends context through HTTPX Responses API. Schema validation previously checked output shape without secret screening. |
| `backend/app/reviews/tasks.py`, `_run_review` | Persists summary, all finding fields, and provenance atomically. Previously accepted structurally valid sensitive text. |
| `backend/app/reviews/routes.py`, `get_reviews` | The only review retrieval route returns attested summaries/findings and PR/repository metadata after SEC-002 authorization. Previously returned supported secrets from historical text. |
| `backend/app/webhooks/service.py`, `backend/app/reviews/queue.py` | Save PR/repository metadata and queued review identity. PR title/branches/URLs can be retained before review. Descriptions, patches, raw prompts, and provider envelopes are not persisted by this pipeline. |
| `backend/app/webhooks/routes.py`, `backend/app/celery_app.py` | Celery receives a review UUID, not source content. All three supported events and queued redeliveries dispatch the same worker. There are no alternate AI clients or automatic provider retries. |
| `backend/app/database.py`, worker exception handling | SQLAlchemy already hides bound parameters. Worker exceptions already become controlled messages without exception chaining. No existing general-purpose source secret scanner was available. |

Commit messages, discussions, repository descriptions, full file blobs, RAG, embeddings, and code chunks are not used as model context. Trusted instructions and configured model remain unchanged; the configured API credential is used only for provider authentication. Model output is strict `ReviewOutput`: summary plus a list of `FindingResult` objects. The frontend receives escaped text through the inbox API; no detail/export endpoint exists.

## 3. Security design

### Detection and redaction

`backend/app/security/screening.py` uses Python's standard library and exposes safe offset/category/confidence metadata and redacted text. Result representations omit text, and scanner representations omit the in-memory cache. The scanner supports:

- GitHub `ghp_`, `gho_`, `ghu_`, `ghs_`, `ghr_`, and `github_pat_` formats within defined lengths.
- OpenAI `sk-`, `sk-proj-`, and `sk-svcacct-` key structures.
- AWS AKIA/ASIA access keys and AIDA/AROA identifiers (conservatively treated as sensitive).
- Google API keys and common Slack token structures.
- Bearer and Basic authentication values.
- Password, API key, secret, credential, authentication token, account key, client secret, and private-key assignments, including common environment/configuration names.
- Embedded credentials in database, HTTP, Redis, and other scheme URLs. The scheme, `@`, host, and path remain usable.
- PEM private-key blocks, including OpenSSH/RSA/EC/encrypted variants, and Azure-style signature/connection key assignments.

Assignments/signatures are medium-confidence conservative matches; recognizable token/key structures are high-confidence. No entropy-only detector is used. Overlaps merge, repeated matches are handled, assignment quotes are retained, and physical newlines and multiline diff prefixes are preserved. No GitHub source is modified.

Bounds: 256,000 UTF-8 bytes per string, 1,000,000 cumulative bytes per scanner operation, 512 matches per string (including literal echoes), at most 512 cached values, 10,000 traversed nodes, and nesting depth 16. Two-pass discovery/redaction counts toward cumulative budgets. Regex alternatives/character classes have fixed bounds without nested unbounded repetition. The existing 80,000-byte context limit also applies after redaction. Invalid UTF-8 strings, NUL, incomplete private-key blocks, unsupported YAML secret block scalars, excessive matches, and processing errors fail closed. This is bounded pattern scanning, not a parser for every programming/configuration language.

### Outbound provider boundary

`request_review` checks input size, decodes the context JSON, and recursively screens every string, including keys. Decoding prevents JSON escaping from hiding multiline input. A discovery pass collects recognizable values across fields; a second pass also removes literal occurrences in earlier fields that lack a credential label. Only the serialized sanitized tree can reach HTTPX. Invalid JSON, scanner failure, or expansion past the context limit results in a controlled `screening` failure before any provider request.

All callers, all three supported webhook actions, queued redeliveries, and direct provider calls use this boundary. Existing model configuration, strict response schema, token limits, HTTPS, no tools, no HTTP retries, and `store=false` remain intact. SEC-002 checks before retrieval, before AI transmission, and before persistence remain unchanged.

### Output, persistence, and display

The provider first validates its envelope and strict review structure. `screen_model` then discovers and redacts strings recursively and revalidates the result. This includes every finding's category, severity, file path, title, explanation, and recommended action, and the review summary; provenance response IDs are screened too. A short-lived scanner instance retains detected input values only within that provider call to remove literal output echoes even without their original credential syntax. Cache state is never global, shared across jobs, logged, or persisted. Generated placeholders are protected from literal-cache replacement.

The worker independently screens/revalidates the entire `ProcessingOutcome`, including provenance, before assigning ORM fields or flushing. Existing atomicity and failure rollback apply. Any invalid post-redaction schema or location fails; no raw fallback is available. A secret-bearing filename can cause location validation to reject the review rather than saving a misleading reference.

After live authorization and the existing scoped database query, the inbox screens/revalidates each complete response. This covers historical summaries, nested findings, repository names, and PR titles without changing database rows. Unscreenable or invalid historical content yields generic HTTP 503 with no raw response. Unattested historical reports remain hidden under the existing contract. No-store behavior and access revocation remain effective.

### Logging and safe failure

Scanner errors contain a fixed message; provider/task/API wrappers suppress original exception chains. Strict review validation hides input values in formatted errors. Worker warning logs contain only the parsed review UUID and controlled error category, with no exception object or payload. Existing controlled Celery errors and database parameter hiding remain in place. No source, request/response body, cache, or secret value is logged by the added code. Captured logs and formatted task tracebacks are checked with synthetic canaries, including actual Celery eager execution.

Input failure makes no AI request. Output or persistence screening failure rolls back results and records Failed with the `screening` category and a controlled explanation. API screening failure returns generic 503. Standard task logs do not include exception locals. Debuggers, instrumentation that capture locals/bodies, custom HTTP debug logging, and host memory dumps require separate operational controls.

## 4. Data flow

```mermaid
flowchart LR
    GH[GitHub PR] --> Hook[Signed webhook: queued UUID]
    Hook --> Worker[Celery claim and SEC-002 authorization]
    Worker --> Fetch[Bounded pinned content retrieval]
    Fetch --> Grant[SEC-002 authorization recheck]
    Grant --> Scan[Provider boundary: decode and input screening]
    Scan --> Redact[Redaction and payload size validation]
    Redact --> AI[OpenAI Responses: store=false]
    AI --> Validate[Validate response structure]
    Validate --> Out[Output screening and revalidation]
    Out --> FinalGrant[SEC-002 authorization recheck]
    FinalGrant --> Guard[Worker outcome screening]
    Guard --> DB[(Atomic safe review persistence)]
    DB --> API[Authorized scoped inbox query]
    API --> Read[Read-time screening: current and historical]
    Read --> UI[Frontend]
    Scan -->|unsafe| Fail[Controlled Failed review]
    Out -->|unsafe| Fail
    Guard -->|unsafe| Fail
    Read -->|unsafe| Deny[Generic HTTP 503]
```

Webhook metadata remains stored under the existing architecture. The safe-persistence step refers to review summary/findings/provenance, not a rewrite of all source metadata.

## 5. Modified files

| File | Purpose |
| --- | --- |
| `backend/app/security/__init__.py` | Local security component package. |
| `backend/app/security/screening.py` | Bounded reusable scanner, offset metadata, recursive redaction, job-local literal echo protection, model revalidation. |
| `backend/app/reviews/provider.py` | Mandatory outbound screening and validated output screening at the sole OpenAI call. |
| `backend/app/reviews/results.py` | Controlled screening failure message and private validation diagnostics. |
| `backend/app/reviews/tasks.py` | Persistence screening and operational failure metadata logging. |
| `backend/app/reviews/routes.py` | Read-time protection of current/historical review responses. |
| `backend/tests/test_sec003.py` | Synthetic unit, boundary, ORM, API, webhook, concurrency, and logging regressions. |
| `docs/security/SEC-003-implementation-report.md` | Design, evidence, verification, and residual risks. |

## 6. Database changes

None. No schema migration, backfill, production data access, or historical rewrite was performed. Existing records remain physically unchanged. For historical remediation, separately authorize a controlled local inventory of affected record IDs/categories/counts, using a supported-pattern scanner without printing values; review a dry run before transactional updates. Rotate any compromised credentials, and address backups, replicas, and already-disclosed provider data separately. A scanner-only inventory cannot establish that historical data is secret-free.

## 7. Regression tests

Tests use synthetic values only, mocked GitHub/OpenAI HTTP, SQLite, dependency overrides, and Celery eager/direct execution. They inspect actual outbound request bodies and ORM writes, rather than only asserting scanner invocation.

| Test ID | Test scenario | Result |
| --- | --- | --- |
| SEC-003-T001 | GitHub token formats | Passed |
| SEC-003-T002 | OpenAI key detection and outbound payload protection | Passed |
| SEC-003-T003 | AWS identifiers and environment secret assignments | Passed |
| SEC-003-T004 | Credentialed database URL; host/path preserved | Passed |
| SEC-003-T005 | Multiline private key redaction | Passed |
| SEC-003-T006 | Multiple, repeated, and overlapping matches | Passed |
| SEC-003-T007 | Normal code/context unchanged and review completes | Passed |
| SEC-003-T008 | Secret in PR description/title | Passed |
| SEC-003-T009 | Secret in patch; hunk structure preserved | Passed |
| SEC-003-T010 | Model echoes known input and independently detectable secrets | Passed |
| SEC-003-T011 | Nested findings and historical file paths sanitized | Passed |
| SEC-003-T012 | Unexpected scanner error prevents provider call | Passed |
| SEC-003-T013 | Provider/worker sanitization errors prevent result writes | Passed |
| SEC-003-T014 | Application/Celery captured logs and formatted errors are safe | Passed |
| SEC-003-T015 | Signed webhook creates job; retrieval, sanitized transfer, validation, safe persistence, inbox | Passed |
| SEC-003-T016 | Opened/synchronize/reopened, duplicate tasks/deliveries, direct provider boundary | Passed |
| SEC-003-T017 | Historical response sanitized without modifying stored values; safe API failure | Passed |
| SEC-003-T018 | Oversize, malformed encoding/JSON, NUL, incomplete keys, YAML blocks, match/depth/byte budgets | Passed |
| SEC-003-T019 | Revoked user denied API history and worker processing; SEC-002 suite | Passed |
| SEC-003-T020 | Concurrent scanners and provider input/output processing keep caches isolated | Passed |

Final verification from `backend/`: `.venv/bin/python -m pytest -q -ra` completed with **384 passed, 0 failed, 2 skipped**, including **57 SEC-003 cases** and all existing SEC-002 tests. The two skipped tests (`tests/performance/test_performance.py:176,256`) require `REVIEWPILOT_PERFORMANCE=1` and disposable PostgreSQL/Redis services. Real-service performance/lock workloads were not run. One existing Starlette/HTTPX TestClient deprecation warning remains. `git diff --check` passed. Frontend tests were not run because frontend code is unchanged. Routine tests require neither Docker nor live cloud access.

## 8. Limitations and residual risks

- Pattern-based screening has false negatives. Unknown formats, unlabeled arbitrary strings, personal data, business secrets, encoded/transformed/fragmented values, unusual quoting, multiline configuration syntax, and unsupported credential structures may escape detection. Literal echo protection does not decode or reconstruct secrets. A private-key body echoed without its recognizable envelope may evade independent detection.
- Conservative assignment detection can redact public/example values, variable expressions, or non-secret identifiers, reducing review quality. Short known values can also redact unrelated literal occurrences within that operation. Redaction can increase field/payload length; schema violations fail rather than silently truncate.
- Sanitization preserves line count where practical, not byte offsets or complete syntax. Secret-bearing paths or ambiguous content may fail the review and require manual handling. Unsupported YAML secret block scalars and incomplete key blocks deliberately block processing.
- Legitimate source still goes to OpenAI. Existing `store=false` remains; this does not itself configure provider retention, abuse monitoring, regional processing, training settings, contracts, or Zero Data Retention. Deployment-specific settings were not inspected or changed. No additional private-repository consent or sensitive-path egress policy was introduced in SEC-003.
- Historical rows, prior logs, backups, source metadata, provider-held data, and credentials already exposed elsewhere remain physically unchanged. Inbox screening protects supported detectable patterns at read time; it cannot undo past disclosure or prove all historical text is safe. Other repository/monitoring metadata APIs and arbitrary direct database readers are outside this review-report response boundary.
- Multiple discovery/redaction passes add bounded CPU/memory overhead. Limits may conservatively reject legitimate large/repetitive inputs. Concurrent in-process provider tests verify cache isolation; real PostgreSQL lock behavior and Redis workloads remain outside the offline run.
- Application-managed prompt/response persistence is absent, but process memory temporarily contains raw retrieval/provider content. Standard exceptions suppress context and logs omit payloads; memory inspection or instrumentation capturing local variables/bodies needs deployment controls. No raw inventories or mappings are stored.

## 9. Acceptance criteria

| Criterion | Verification status |
| --- | --- |
| Reusable backend sensitive-data screening | Verified: security component and unit tests. |
| Supported credential and secret patterns detected | Verified: category parameterization and multiple-match tests. |
| Redacted before OpenAI transmission | Verified: actual MockTransport outbound bodies. |
| All existing AI paths enforce screening | Verified: sole provider call plus all supported webhook workflows, duplicate and direct-call tests. |
| Preserve normal code context where possible | Verified: normal context equality and line/hunk tests. |
| Unscreenable content never forwarded | Verified: failing/oversized/malformed inputs make no provider request. |
| AI outputs screened before persistence | Verified: provider/worker boundaries and before-flush assertions. |
| Nested findings sanitized | Verified: actual nested finding fields and historical paths. |
| New review records omit detected secrets | Verified: pre-flush guard and saved-row/API assertions. |
| Historical reviews cannot expose supported patterns through affected API | Verified: nonmutating read-time screening and generic 503. |
| Application/worker logs omit detected secrets and payloads | Verified: metadata-only logging, captured logs, controlled Celery traceback. |
| Safe security failure behavior | Verified: Failed lifecycle, rollback, no raw fallback, generic API denial. |
| Existing review functionality operational | Verified offline: existing backend suite. |
| SEC-002 authorization preserved | Verified: unchanged access code and authorization regressions. |
| Comprehensive regression tests implemented | Verified: SEC-003-T001–T020 coverage above. |
| Tests pass or blockers documented | Verified: final command results and workload exclusions below. |
| No unrelated functionality changed | Verified: focused source/test/report diff; regenerated test evidence restored. |
| SEC-004 untouched | Verified: no webhook/cost-control implementation changes. |

## 10. Recommended next task

SEC-004 — Webhook Security and AI Cost Protection. Not implemented as part of this change. No commit, push, pull request, deployment, or production migration was performed.
