# REQ-004 · Repository context at the reviewed snapshot

## 1. Executive summary

ReviewPilot can supplement a complete pull-request diff with selected evidence from the authorized repository. The worker resolves immutable Git objects, ranks candidate files, screens complete retrieved files, and passes bounded excerpts to the existing OpenAI reviewer. Diff-only remains the default. The frozen REQ-002 pilot exercises both modes with the same scenarios and matcher.

## 2. Previous behavior

The worker claimed each review atomically, checked the live GitHub grant, retrieved a complete comparison at verified base and head SHAs, and checked that the PR still matched that comparison. Its only code evidence was the diff. The provider screened that input, admitted one paid attempt, and validated and screened the structured output. The task persisted the outcome and provenance together.

## 3. Architecture

```mermaid
flowchart TD
    A[Signed webhook and deduplicated review] --> B[Celery claim and live GitHub grant]
    B --> C[Complete pinned PR comparison]
    C --> D{Repository context enabled?}
    D -->|Yes| E[Recheck grant and resolve commit tree and blobs]
    D -->|No| F[Screen PR diff]
    E --> G[Rank files and screen full text before excerpts]
    G --> H[Screen and budget assembled input]
    H --> I[Recheck grant and durably reserve quota]
    I --> J[Final live grant under connection lock]
    F --> K[Durably reserve quota]
    J --> L[Existing OpenAI Responses request]
    K --> L
    L --> M[Validate and screen results]
    M --> N[Recheck grant and persist outcome and provenance]
```

The existing worker task owns claim, failure handling and persistence. The retrieval service depends on a small snapshot reader interface. Production uses the existing GitHub client. The evaluator supplies a read-only adapter over frozen synthetic trees.

## 4. Retrieval strategy

The selector scans bounded tree metadata for regular text blobs. Direct changed paths rank first. It then considers imports visible in validated diff hunks, conventional test names and applicable test configuration, guidance in the changed directory or its ancestors, language-specific dependency manifests, and nearby same-language files whose names match identifiers in the diff. Root architecture notes under `docs/` are also eligible. Scores descend in that order, with deterministic path ordering at equal scores and a small preference for head evidence. A snapshot and path appear at most once in the selected list.

Nearby source excerpts expand over contiguous full lines around the first changed line that can be located from the diff. Other files generally use leading lines. Dependencies use bounded text excerpts from approved manifests such as `pyproject.toml` and `package.json`. Lockfiles, symlinks, submodules, generated assets, binary text, Git LFS pointers, and commonly sensitive paths are excluded. Repository content never drives external requests or command execution.

## 5. Snapshot consistency

The review's stored `commit_sha` pins head evidence. The approved comparison pins a base SHA during processing and records it with the review. There is no queued base SHA column. Removed and renamed paths may receive base evidence. A rename uses the previous path on base and the new path on head. Old-side diff line anchors apply to base excerpts only when the comparison's merge base equals the pinned base.

GitHub resolves each commit SHA to its tree SHA. The worker then fetches regular blobs by SHA and verifies decoded length and Git blob hash. The SHA chain uses the repository name from the current authorization check and never follows returned object URLs. A fork or unknown head repository is ineligible for head evidence. Unavailable Git objects lead to partial context or diff-only fallback. A missing or stale required diff still follows the existing review failure path. [GitHub commits API](https://docs.github.com/en/rest/git/commits) · [GitHub trees API](https://docs.github.com/en/rest/git/trees) · [GitHub blobs API](https://docs.github.com/en/rest/git/blobs)

## 6. Context limits

| Worker setting | Default | Meaning |
| --- | --- | --- |
| `AI_CONTEXT_ENABLED` | `false` | Enables repository-aware selection |
| `AI_CONTEXT_MAX_CANDIDATES` | 40 | Highest-ranked candidates eligible for a blob fetch |
| `AI_CONTEXT_MAX_FILES` | 6 | Blob fetch attempts |
| `AI_CONTEXT_MAX_FILE_BYTES` | 24,000 | Maximum decoded bytes per candidate |
| `AI_CONTEXT_MAX_TOTAL_BYTES` | 72,000 | Sum of declared decoded bytes charged across blob attempts |
| `AI_CONTEXT_MAX_EXCERPT_BYTES` | 2,000 | Maximum screened UTF-8 bytes per excerpt |
| `AI_CONTEXT_MAX_TOKENS` | 6,000 | Conservative token allocation for the serialized supplement |
| `AI_CONTEXT_MAX_GITHUB_REQUESTS` | 12 | Supplemental Git commit, tree and blob request attempts |
| `AI_CONTEXT_TIMEOUT_SECONDS` | 15 | Supplemental request deadline checked before requests and while streaming |
| `AI_CONTEXT_ALLOWED_EXTENSIONS` | `.py,.pyi,.js,.jsx,.ts,.tsx,.go,.rs,.java,.rb,.md,.rst,.toml,.mod,.json,.ini,.cfg,.yaml,.yml,.txt` | Comma-separated suffix allowlist |
| `AI_CONTEXT_EXCLUDED_PATTERNS` | Empty | Comma-separated, case-sensitive shell patterns matched against repository-relative paths |

Built-in exclusions apply in addition to configured patterns. Numeric limits must be positive. The implementation caps the settings at 200 candidates, 20 blob attempts, 48,000 bytes per file, 144,000 total blob bytes, 8,000 bytes per excerpt, 16,000 supplemental tokens, 32 supplemental requests and 30 seconds. A Git commit response is capped at 128,000 bytes and a tree response at 2,000,000 bytes. GitHub-truncated trees are omitted. The request cap covers Git objects. Authorization and the required PR comparison use the existing client paths and timeouts.

## 7. Security controls

SEC-002 supplies the live GitHub App installation and user grant. The worker checks the same selected grant before supplementary retrieval. GitHub authorizes each object request using the user token. Forbidden or invalid credentials fail the review. Missing objects and transient object-fetch errors can yield partial or fallback evidence, subject to a successful live grant check at egress. Context is held in the current review's memory.

For opted-in reviews the egress callback rechecks the grant after screening, durably admits quota, and checks the grant again under the PostgreSQL connection row lock. It retains that lock through the provider call. Application revocations committed before that check block the send, and conflicting revocation writes serialize behind the lock. A GitHub-side permission change after the last live check can race an in-flight HTTP request. A denial after durable admission consumes the attempt and releases its concurrency slot. The final authorization check still gates persistence.

SEC-003 screens the full decoded files, their paths, and the diff in a shared request-local scanner. The worker takes whole-line excerpts from screened text and screens the outgoing excerpts again. A scanner error aborts before admission. Output is still screened and validated. Paths stored as provenance are screened. Application diagnostics use controlled error categories and counts without logging source or credentials.

SEC-004 still controls worker claim, duplicate execution, quota and concurrency. The provider continues to disable tools and uses `store=false`. External retention and provider account controls need deployment-specific verification.

## 8. AI integration

The authorized, screened diff is preserved within the existing 80,000-byte input bound. The supplemental evidence is a separate JSON field in the model input. The provider selects application-authored instructions for the effective review mode. Repository-authored guidance stays in the same untrusted input field as other supplemental evidence. The JSON schema and supported new-side finding locations still come from the existing review contract.

The token allowance counts one token per UTF-8 byte of the added, screened JSON, including escaping, metadata and framing. This is conservative for byte-level BPE. If the next ranked entry would exceed the budget, the worker omits it and all subsequent entries. Findings remain grounded in locations supported by the complete PR diff.

## 9. Review modes

Set `AI_CONTEXT_ENABLED=false` or leave it unset for diff-only. Set `AI_CONTEXT_ENABLED=true` in the worker environment to opt in. This path needs GitHub App Contents read permission for the repository and its existing live user grant. A successful run with no supplemental evidence uses the original diff-only prompt and records the fallback.

The evaluator defaults to diff-only. From `backend/`, use `python -m evaluation offline --review-configuration repository-aware --output <new-directory>` for the synthetic repository-aware run. The `plan` and `real` commands accept the same option. The plan digest binds the selected configuration, prompt, retrieval defaults and allowance. Real model runs retain the existing approval and confirmation procedure.

## 10. Context provenance

The existing `reviews.analysis_provenance` JSON stores the effective `review_mode`. An opted-in run stores `repository_context` with the review ID, GitHub repository ID, configuration hash, outcome and omission counts. Selected items carry their path, side, immutable snapshot SHA, inclusive line range, type, score, selection reason and truncation flag. Outcomes are `complete`, `partial` or `fallback`. For opted-in runs the input digest identifies the screened payload actually assembled for the provider. Stored excerpts are unnecessary for provenance, and the application only persists metadata.

The review inbox keeps its current contract. Evaluation output records the requested configuration, effective prompt version, and metadata for each repository-aware scenario.

## 11. Database changes

The existing JSON column and transactional outcome write support the new provenance. Historical provenance without context fields is read as diff-only. No migration is required.

## 12. Modified files

| Files | Purpose |
| --- | --- |
| `backend/app/config.py`, `backend/.env.example` | Worker mode and limit configuration |
| `backend/app/github/service.py` | Bounded immutable Git object access |
| `backend/app/reviews/repository_context.py` | Discovery, ranking, retrieval, excerpts and screened assembly |
| `backend/app/reviews/service.py`, `provider.py`, `results.py` | Worker integration, egress checks, prompt and provenance |
| `backend/evaluation/snapshot.py`, `dataset.py` | Frozen snapshot adapter and fixture compatibility |
| `backend/evaluation/runner.py`, `live.py`, `__main__.py`, `README.md` | Mode selection, isolation check, reporting and approval-bound planning |
| `backend/tests/test_repository_context.py`, `test_review_processing.py`, `conftest.py` | Feature regressions and offline fixture isolation |

## 13. Regression tests

Abbreviated evidence names refer to `backend/tests/test_repository_context.py` unless a suite is named.

| Test ID | Scenario | Status | Evidence |
| --- | --- | --- | --- |
| REQ-004-T001 | Pinned head | Passed | Ranking and categories test uses an older head alongside a newer snapshot |
| REQ-004-T002 | Base/head separation | Passed | Renamed and deleted files use the correct side |
| REQ-004-T003 | Nearby source | Passed | Ranking and changed-anchor excerpt tests |
| REQ-004-T004 | Related module | Passed | Import ranking and PR-16 helper |
| REQ-004-T005 | Guidance | Passed | README selection and untrusted input in the worker test |
| REQ-004-T006 | Tests and configuration | Passed | Test path and pytest configuration selection |
| REQ-004-T007 | Dependency metadata | Passed | Python manifest selection |
| REQ-004-T008 | Deterministic ranking | Passed | Same order with reversed tree entries |
| REQ-004-T009 | Type restrictions | Passed | Excluded paths, generated files, symlinks and submodules |
| REQ-004-T010 | File size | Passed | File limit omits before blob fetch |
| REQ-004-T011 | Total bytes | Passed | Blob attempts stay within decoded byte allowance |
| REQ-004-T012 | Token budget | Passed | Serialized supplement is bounded and highest-ranked evidence is retained |
| REQ-004-T013 | Binary input | Passed | Invalid UTF-8, NUL and LFS pointers rejected |
| REQ-004-T014 | Rename | Passed | Old path on base, new path on head |
| REQ-004-T015 | Unavailable snapshot | Passed | Missing SHA, mismatched replies and persisted fallback |
| REQ-004-T016 | Revoked before retrieval | Passed | Worker stops before Git object requests |
| REQ-004-T017 | Revoked before egress | Passed | Revocation after retrieval and admission blocks HTTP send |
| REQ-004-T018 | Secret redaction | Passed | Synthetic key screened in input and model output |
| REQ-004-T019 | Prompt trust boundary | Passed | Repository directive appears only in input and tools are absent |
| REQ-004-T020 | Duplicate candidate | Passed | Imported helper selected once across relevance signals |
| REQ-004-T021 | Diff-only | Passed | Worker skips Git objects and uses original prompt |
| REQ-004-T022 | Repository-aware | Passed | Worker sends screened diff and evidence to mocked transport |
| REQ-004-T023 | Provenance | Passed | Worker persists selected paths, SHA, ranges and exact screened payload digest |
| REQ-004-T024 | Timeout and rate limit | Passed | No retry or ref substitution after simulated upstream failures |
| REQ-004-T025 | Cross-repository isolation | Passed | Concurrent isolated Git endpoints for identical file paths |
| REQ-004-T026 | Concurrent snapshots | Passed | Concurrent snapshot requests keep content and provenance scoped |
| REQ-004-T027 | SEC-002 | Passed | Existing authorization suite and worker revocation tests |
| REQ-004-T028 | SEC-003 | Passed | Existing screening suite and malformed secret block failure |
| REQ-004-T029 | SEC-004 | Passed | Existing quota suite, repository-aware quota denial and task replay checks |
| REQ-004-T030 | REQ-002 baseline | Passed | Existing evaluator suite and frozen PR-16 mode comparison |

Both offline pilot modes completed 25 of 25 scenarios. The diff-only run reproduced the frozen baseline’s scenario finding payloads, prompt and output schema versions. Both modes used the same scenario order and matcher. Plan preflight produced different confirmation digests and included the supplemental token allowance for repository-aware mode. PR-16 selected `sync/timing.py` at its frozen head SHA with reason `module_import`. Its helper specifies seconds. The baseline comparison contains the same diff without supplemental evidence. Scripted outputs establish pipeline behavior and provide no measurement of model quality.

## 14. Performance and cost considerations

Defaults allow at most 12 supplemental Git requests and 6,000 conservatively estimated supplemental tokens. A same-repository PR with one head tree and six selected blobs needs eight successful Git object requests. Deleted and renamed files can add a base lookup. The worker stops or uses partial evidence when an upstream timeout or rate limit prevents further retrieval. There are no supplemental request retries.

Opted-in reviews make extra live authorization checks and hold a connection lock through provider HTTP. Reviews sharing that connection and monitoring changes can queue behind it. The deadline caps new retrieval work, subject to HTTP transport phase timeouts and the existing Celery limits. No repository-aware latency or paid cost measurements were made.

## 15. Limitations and residual risks

Ranking uses path and lexical heuristics. It can miss imports outside the visible diff, dynamic calls, monorepo aliases and language-specific dependency graphs. It prioritizes one hunk anchor per file. Files outside the suffix allowlist, large tree responses and stale snapshots reduce coverage. The fork head rule limits evidence for fork PRs. Excerpt and token budgets favor high-ranked evidence and may omit useful lower-ranked files.

Prompt isolation limits authority but cannot guarantee semantic resistance to an adversarial prompt. Pattern-based secret screening can miss unknown formats or encoded secrets. Actual GitHub-side permission changes and network egress cannot share a transaction. Staging authorization behavior, provider account data handling and production rollout remain separate verification work.

## 16. Acceptance criteria

| Criterion | Verification |
| --- | --- |
| Repository-aware retrieval | Passed · T022 |
| Diff-only operational | Passed · T021, T030 |
| Immutable references for all evidence | Passed · T001, T002, T014, T015 |
| Nearby source | Passed · T003 |
| Related source | Passed · T004 |
| Repository guidance | Passed · T005 |
| Test configuration | Passed · T006 |
| Dependency metadata | Passed · T007 |
| Deterministic ranking | Passed · T008, T020 |
| Type restrictions | Passed · T009, T013 |
| File-size limit | Passed · T010 |
| Total content limit | Passed · T011 |
| Supplemental token budget | Passed · T012 |
| Bounded Git object requests | Passed · T011, T024 |
| Unauthorized evidence excluded | Passed · T016, T025, T027 with mocked GitHub |
| Revocation prevents protected egress | Passed · T017 and T027 for revocations detected by the application or live GitHub check |
| SEC-003 screening for supplemental data | Passed · T018, T028 |
| Repository content stays untrusted | Passed · T019 request-boundary checks |
| Provenance | Passed · T023 |
| Transparent fallback | Passed · T015, T024 |
| Existing review path | Passed · worker, review processing and backend regression suites |
| Quota and deduplication | Passed · T029 |
| REQ-002 baseline compatibility | Passed · T021, T030 |
| Context-dependent pilot evidence | Passed · PR-16 |
| Comprehensive regression tests | Passed · T001–T030 |
| Relevant suites run and blockers recorded | Passed · full backend suite below |
| Scope limited to REQ-004 | Passed · final diff review |

The full backend suite completed with **516 passed, 0 failed, 0 skipped and 0 blocked** in 197.83 seconds. It included the 38 REQ-004 tests, the SEC-002/003/004 and REQ-002 suites, and the opt-in disposable PostgreSQL, Redis, Alembic and Celery suites. GitHub and OpenAI requests in those tests used mock transports. Pytest reported one existing Starlette TestClient deprecation warning. Hosted GitHub and OpenAI verification and paid comparison remain outside this run.

## 17. Next task

REQ-005 · Complete Finding and Report Contract.
