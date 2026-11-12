# REQ-005 — Complete Finding and Report Contract

## 1. Executive summary

ReviewPilot now produces versioned advisory reports with separate evidence, potential impact, and recommendations. Reports expose the model's category and confidence, prioritize findings by severity, and link supported new findings to the exact reviewed commit. New and historical completed reviews share the existing authorized inbox endpoint.

## 2. Original gaps

REQ-001 identified incomplete objectives, free-text categories, missing evidence and impact, hidden category and confidence, file-first ordering, missing code permalinks, and missing advisory language. The existing pipeline already pinned the PR head, validated new-side diff ranges, and persisted results atomically. REQ-005 extends that pipeline and its existing status handling. [Gap analysis](REQ-001-gap-analysis.md) · [Traceability matrix](REQ-001-traceability-matrix.md) · [Backlog](REQ-001-implementation-backlog.md)

## 3. Prompt contract

| Profile | Prompt version |
| --- | --- |
| Changed-file diff, including repository-context fallback | `review-diff-v2` |
| Changed-file diff with selected repository context | `review-repository-v2` |

Both profiles cover correctness (logic, conditions, boundaries, nulls, transformations and integrity), security (injection, authorization, exposure, unsafe inputs and dangerous paths), reliability (errors, concurrency, resource lifecycle, retries, idempotency and state), and test adequacy (changed behavior, boundaries, errors and important security/reliability paths). They ask for concrete and actionable findings, require evidence grounded in supplied material, allow uncertainty and empty reports, and treat repository content as untrusted. Successful review provenance records the selected prompt and finding schema together. The prompt identifier changes when that profile's instructions materially change.

## 4. Finding schema

| Field | Version 2 validation |
| --- | --- |
| `title` | Required, nonblank, up to 200 characters |
| `category` | `Correctness`, `Security`, `Reliability`, or `Test Adequacy` |
| `severity` | Existing `High`, `Medium`, or `Low` |
| `confidence` | Required numeric model estimate from 0 through 1 |
| `file_path` | Required, 1–512 characters, normalized repository-relative path |
| `start_line`, `end_line` | Required positive 32-bit integers; inclusive range up to 51 lines, all supported by the new-side diff |
| `explanation` | Required existing description, up to 2,000 characters |
| `evidence` | Required, nonblank, up to 2,000 characters |
| `impact` | Required, nonblank, up to 2,000 characters |
| `recommended_action` | Required existing recommendation, up to 2,000 characters |

The response also requires the exact head SHA and a nonblank summary of up to 4,000 characters. Up to 30 findings are accepted, including an empty list. Unknown model fields are rejected. For equal path, range, category and whitespace/case-normalized title, the first finding is kept. Deduplication runs after every returned location has passed validation.

Version 1 covers completed reports with historical analysis provenance. Stored version identifiers are left as recorded. Unknown prompt versions and historical optional fields are represented as null when unavailable. Reports without confirmed execution provenance retain their existing unavailable state.

## 5. Evidence and impact

Evidence explains what in the supplied diff or approved context supports the finding. Potential impact explains the consequence if the finding is correct. They are distinct fields validated at provider parse time and screened before storage and again before display. Missing, blank, or oversized fields fail the report through the existing controlled output-error path. Reviewers assess semantic support and practical consequences.

## 6. Reference integrity

The GitHub comparison is read under the existing repository grant and pinned to the review head SHA. Each inclusive line must appear in a new-side hunk for the exact path, and removed files are ineligible. Input and output screening cannot retarget a finding by changing a filename or introducing an ambiguous redacted filename. Any invalid model reference fails the entire review with a controlled error and no partial writes. The existing worker claim and paid-attempt boundary prevent automatic replay.

The API builds the code URL from the fresh GitHub repository name verified against the stored numeric repository ID, the review's immutable SHA, and the validated path and range. It uses a fixed `https://github.com` origin, encoded path segments, and `#Lx` or `#Lx-Ly`. Markdown links add `?plain=1` for line selection. An unavailable or redacted reference yields a null URL. GitHub applies its own authorization when a developer opens a private file. [GitHub permanent file links](https://docs.github.com/en/repositories/working-with-files/using-files/getting-permanent-links-to-files) · [GitHub line-link format](https://docs.github.com/en/get-started/writing-on-github/working-with-advanced-formatting/creating-a-permanent-link-to-a-code-snippet)

## 7. Persistence

Alembic revision `0010` follows `0009` and adds nullable `review_findings.evidence` and `review_findings.impact` text columns. Upgrading preserves IDs, rows, foreign keys, and retry lineage. The migration does not backfill historical text. Downgrading drops the two new columns and their contents. Prompt and schema versions use the existing `reviews.analysis_provenance` JSON column. The worker saves evidence, impact, summary, provenance and Completed status in the same transaction.

## 8. API contract

`GET /api/reviews` adds `prompt_version`, `finding_schema_version`, and `review_mode` at the report level. Every finding keeps its existing ID, title, category, severity, confidence, path, lines, explanation and `recommended_action`, and adds nullable `evidence`, `impact`, and `code_url`. Code links are available for version 2 reports with safe references. Legacy category strings and nullable confidence or location are returned as stored after screening. Unverified, failed, queued and running attempts retain their existing result visibility and status semantics.

## 9. Frontend presentation

The report shows the advisory notice, analysis scope, and summary. Each card displays severity, title, category, location, available code link, rounded model confidence percentage, explanation, evidence, potential impact, and recommendation. Legacy cards explain when evidence or impact is unavailable. The API supplies High → Medium → Low order with the existing path, start line and ID tie-breakers. The UI renders that order. Native disclosures and anchors retain keyboard navigation and visible focus. React renders model text as escaped text.

## 10. Security

- SEC-002 continues to require a live repository grant before report serialization. Code links use metadata from that same grant.
- SEC-003 screens provider input, provider output, persistence and authorized report reads. Regression tests place synthetic secrets in evidence, impact and recommendations. Raw provider output stays inside the worker.
- SEC-004 keeps the existing quota, concurrency, worker claims, durable admission and deduplication. Invalid output uses the existing terminal failure handling.

## 11. Compatibility

- REQ-002 keeps its frozen dataset, archived result, and legacy offline default. `python -m evaluation offline --finding-contract current --output <new-directory>` exercises version 2. The scorer uses issue terminology in title/evidence for version 2 because category now identifies a broad objective. Real evaluation plans pin the current prompt and schema digests. Scripted results measure contract behavior.
- REQ-004 keeps its reviewed-snapshot retrieval, file and token limits, selected context provenance, and diff-only fallback. Code links remain anchored to the changed-file diff.
- REQ-004A still creates a separate attempt under its existing access, quota and idempotency rules. Successful retries use the active prompt and schema and retain the failed parent and retry link.

## 12. Modified files

| Area | Files |
| --- | --- |
| Review backend | `backend/app/reviews/{provider,references,results,routes,service,tasks}.py` |
| GitHub grants | `backend/app/github/{access,routes}.py` |
| Storage | `backend/app/models/review.py`, `backend/alembic/versions/0010_finding_contract.py` |
| Evaluation | `backend/evaluation/{__main__,live,runner,scoring}.py` |
| Backend tests | `backend/tests/test_{evaluation,finding_contract,manual_retry,models,repository_context,review_inbox,review_processing,review_tasks,sec003}.py`, `backend/tests/performance/{bootstrap,test_req003}.py` |
| Frontend | `frontend/src/{ReviewInbox.tsx,styles.css}`, `frontend/tests/review-inbox.test.mjs` |
| Documentation | This implementation report |

## 13. Tests

| Verification | Passed | Failed | Skipped | Blocked |
| --- | ---: | ---: | ---: | ---: |
| Full backend with disposable PostgreSQL and Redis, before final worker schema tightening | 597 | 0 | 0 | 0 |
| Full backend with the final worker contract, before retry | 596 | 1 | 0 | 0 |
| Isolated worker-load retry | 1 | 0 | 0 | 0 |
| Frontend automated tests | 37 | 0 | 0 | 0 |
| Headless Chrome keyboard and focus check | 1 | 0 | 0 | 0 |

The backend runs included PostgreSQL migration upgrade and downgrade, admission races, and real-process worker and queue tests with mocked external HTTP. The failed worker-load repetition completed 100 reviews with 100 mocked provider calls. It measured 47.82 seconds p95 for large jobs against a 5-second threshold, alongside an approximately 47-second gap in wall-clock samples. The isolated retry passed all three 100-job repetitions with a worst class p95 of 0.72 seconds. Frontend type checking and Vite build passed. The repository has no frontend lint script or configuration.

The frozen evaluation reproduced all 25 legacy scenario outputs and non-timing scores. The current contract completed all 25 mock scenarios in diff-only mode and all 25 in repository-aware mode. Chrome Tab and Enter opened the report and finding disclosures and reached the pinned code link with a visible focus outline.

| Requested coverage | Evidence |
| --- | --- |
| T001–T010, T045 | Prompt, schema bounds, field requirements, deduplication and terminal invalid-output tests in `test_finding_contract.py` and `test_review_processing.py` |
| T011–T017, T044 | Valid and invalid ranges, encoded links, stale/cross-repo protection and stable severity ties in `test_finding_contract.py` and `test_review_processing.py` |
| T018–T025 | Atomic persistence, legacy API and migration checks, authorization and synthetic secret tests in `test_review_processing.py`, `test_review_inbox.py`, `test_models.py`, `test_req003.py`, and `test_sec003.py` |
| T026–T036 | Rendering, ordering, focus styling, native disclosure and link semantics, legacy and escaped text in `review-inbox.test.mjs` |
| T037–T043 | Diff-only and repository-aware pipelines, retry lineage and current schema, SEC-002/003/004 and both evaluator contracts in the backend suite |

## 14. Limitations

Live OpenAI output quality, production migration behavior, and hosted browser/GitHub access were outside this verification. Prompt/schema identifiers are attached to completed analysis. Failed attempts retain controlled errors and have no completed-analysis provenance. The confidence estimate is a model score. The REQ-005 portions of original AC-004 and AC-008 cover the finding fields and advisory notice. Human disposition and independent tool evidence remain later work.

## 15. Acceptance criteria

| Criterion | Result | Evidence |
| --- | --- | --- |
| Prompt covers correctness | Passed | T002 |
| Prompt covers security | Passed | T002 |
| Prompt covers reliability | Passed | T002 |
| Prompt covers test adequacy | Passed | T002 |
| Prompt version recorded | Passed | T001, T037–T039 |
| Finding schema version recorded | Passed | T018–T021, T037–T039 |
| New findings require evidence | Passed | T003–T004 |
| New findings require impact | Passed | T003, T005 |
| Category validated and displayed | Passed | T006, T026 |
| Severity validated and displayed | Passed | T007, T031 |
| Confidence validated and displayed | Passed | T008, T027 |
| Recommendation preserved and displayed | Passed | T003, T030 |
| File and line references validated | Passed | T011–T013, T016 |
| Code links use immutable reviewed commits | Passed | T014–T017, T032 |
| Findings prioritized by severity | Passed | T031, T044 |
| Advisory language visible | Passed | T034 |
| New fields persist correctly | Passed | T018, T020 |
| API exposes the required fields | Passed | T021 |
| Legacy findings remain readable | Passed | T019–T021, T033 |
| Completed zero-finding results remain distinct | Passed | T024, inbox rendering |
| Failed reviews remain distinct | Passed | T025, inbox rendering |
| SEC-002 authorization | Passed | T022, T040 |
| SEC-003 sanitization covers new fields | Passed | T023, T041 |
| SEC-004 quotas and deduplication | Passed | T042, T045 |
| REQ-004 repository-aware reviews | Passed | T038 |
| REQ-004A manual retry | Passed | T039 |
| REQ-002 baseline compatibility | Passed | T043, archived-result comparison |
| Comprehensive automated regression tests implemented | Passed | T001–T045 matrix above |
| Relevant tests executed and exceptions documented | Passed | Test outcomes above |
| Implementation report created | Passed | This report |
| REQ-006 remains outside the change | Passed | Source diff inspection |

## 16. Next task

REQ-006 — Run Isolated Validation and Report Tool Evidence.
