# Genuine review completion

The previous processor was an empty function. The Celery task marked any normal
return Completed, so a successful task did not establish that code was reviewed.
This local change replaces that boundary; deployed behavior still needs verification.

## Completion contract

1. A conditional Queued → Running database update claims a review, committed before
   any external requests. Duplicate tasks for Running, Completed or Failed do nothing.
2. The processor requires explicit OpenAI and GitHub App configuration, and selects
   a connected installation through an active monitoring subscription belonging
   to that connection's user. GitHub authorizes actual repository access.
3. It retrieves PR metadata, checks repository identity and the exact review SHA,
   compares full base/head SHAs, then checks the PR again. A moved head/base fails
   explicitly. The local PR's mutable `head_sha` is never the analysis target.
4. Complete unified patches become a bounded context. Missing, binary, oversized,
   truncated or otherwise unsupported diffs fail before AI analysis. Nothing is
   silently omitted or replaced by mock content.
5. OpenAI Responses receives untrusted PR data separately from trusted review
   instructions, no tools, `store=false`, a strict generated JSON schema, and an
   output token cap. The model is explicitly configured. There are no HTTP retries.
   The contract follows [OpenAI's structured-output documentation](https://developers.openai.com/api/docs/guides/structured-outputs?api-mode=responses).
6. Only a completed provider response with valid structured content is accepted.
   Refusals and incomplete responses fail. Validation checks commit SHA, summary,
   severity, category, confidence, finding text, changed-file paths and inclusive
   new-side diff lines. A valid zero-findings result is accepted.
7. The processor returns an explicit validated `ProcessingOutcome`. The worker
   revalidates the outcome, rejects a changed row SHA, persists summary/findings
   and provenance, flushes those writes, then commits Completed in one transaction.
   Flush/commit failures roll back all result writes. Controlled error codes and
   actionable messages describe configuration, access, snapshot, context, provider,
   output and persistence failures. Raw payloads and exception text are not exposed.

If the database is also unavailable while recording failure, the task raises a
sanitized persistence error; the row may remain Running. It cannot record a
trustworthy failure state until database access returns. A connection lost during
commit can have an indeterminate client outcome, but results and completion are
atomic in PostgreSQL: a committed Completed row includes the report and provenance.

## Scope and limits

- At most 40 changed files and 80,000 UTF-8 bytes of serialized context, including
  PR title/description. PR descriptions over 8,000 characters fail explicitly.
- GitHub PR responses are capped at 128 KB; comparison responses at 512 KB. Full
  SHA comparison requests avoid mutable branch refs. GitHub's comparison file cap
  is larger than the supported scope; mismatched file counts fail.
  See [GitHub's comparison API](https://docs.github.com/en/rest/commits/commits#compare-two-commits).
- At most 6,000 output tokens, 256 KB HTTP response, 30 findings, a 4,000-character
  summary, and bounded finding fields. Default provider timeout is 60 seconds.
- Finding locations must occur in complete new-side diff hunks; arbitrary file and
  line references are rejected. Deleted-file changes are included in context, but
  cannot receive a new-side finding. Binary changes and patchless pure renames are
  unsupported and fail the review, rather than becoming a partial success.
- Context is the PR diff. No repository cloning, RAG, embeddings, code execution,
  test/lint validation, email, or GitHub comment publication is implemented.
  Schema/location validation does not prove an AI finding is semantically correct.
  Treating content as untrusted mitigates prompt injection; it cannot eliminate
  all model errors. The inbox states the diff scope and renders plain escaped text.
- The base commit was not captured by earlier webhook rows. A stale head is rejected
  rather than reconstructing historical PR scope from a guess. A fresh review is
  required for the current commit.
- Existing limitations remain: no automatic retries, recovery leases, transactional
  outbox, or user-facing rerun endpoint. Investigation and explicit operator action
  are required for stranded jobs; changing a PR commit creates a fresh webhook run.

## Historical reviews

A read-only aggregate inspection on October 12, 2026 found two Completed rows in
the workspace's configured database: zero with summaries, zero with findings.
The query ran inside `SET TRANSACTION READ ONLY` and returned only counts.
No records, schema, or production configuration were changed.

Migration `0006` adds nullable provenance and error-code columns. It deliberately
leaves all existing status/history untouched. New provenance contains version,
provider/model, response ID, commit/base SHA, context SHA-256 and file/finding
counts. The API attests to analysis only when a Completed row has valid provenance
matching its commit and persisted finding count, plus a nonempty summary.
Without that proof, the UI displays “Analysis unverified / unavailable” and
withholds legacy report content. No historical row is inferred to be a genuine
zero-findings review. Reanalysis should create a new explicitly authorized run;
do not blindly reset or relabel old rows.

After migration, a read-only inventory of historical unverified rows can use:

```sql
SELECT count(*) FROM reviews
WHERE status = 'Completed' AND analysis_provenance IS NULL;
```

## Configuration and rollout (requires deployment approval)

1. Select a model available to the OpenAI project that supports Responses strict
   JSON-schema outputs. Configure `OPENAI_API_KEY` and `OPENAI_REVIEW_MODEL` on
   the worker; optionally set `OPENAI_REVIEW_TIMEOUT_SECONDS` (1–120 seconds).
2. Configure the worker's existing GitHub App credentials, DATABASE_URL and
   REDIS_URL. Ensure App Contents/Pull requests read permissions, repository
   installation access and an active connected monitoring subscription.
3. Stop/drain old placeholder workers. Apply `alembic upgrade head` from `backend`
   to install revision `0006`, then deploy the updated API, worker and frontend.
   Running old workers cannot produce provenance and their completions will remain
   unverified. Resolve stranded Running rows only after investigating execution.
4. Verify a fresh controlled PR end to end: webhook delivery, immutable SHA,
   Running claim, successful provider request, persisted report/provenance, Completed,
   authenticated inbox rendering and isolation from an unrelated user. Also verify
   a genuine zero-findings run and a configuration/provider failure. Paid provider
   calls for this deployment check need separate approval; unit tests use mocks.
5. Check historical rows remain unverified and duplicate task delivery does not
   generate another provider request. Monitor safe failure codes and stranded jobs.

No commit, push, deployment, production configuration change or database mutation
was performed for this implementation. Automated tests use isolated SQLite and
mocked GitHub/OpenAI HTTP; migrations are verified as offline PostgreSQL SQL.
