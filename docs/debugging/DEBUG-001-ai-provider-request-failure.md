# DEBUG-001 — AI provider request failure after review queueing

## Problem summary and observed failure

The ReviewPilot inbox showed `aatmaneoulmouden/todo` PR #7, commit
`b7e7f333e13772f983639f5ec39ab16176555c5f`, as **Failed / Processing unavailable**.
Its details showed “The AI provider request failed. Check model access, quota and
availability, then request a new review.” The reported initial status was Queued.

## Affected workflow and code evidence

1. The signed GitHub webhook validates and persists the review, then dispatches
   through [`ingest_and_dispatch`](../../backend/app/webhooks/routes.py#L66).
2. [`_run_review`](../../backend/app/reviews/tasks.py#L35) claims the queued
   row and commits Running. [`process_pull_request_review`](../../backend/app/reviews/service.py#L100)
   verifies the GitHub grant, fetches the pinned diff and verifies access again.
   When enabled, supplemental context retrieval uses immutable snapshots and
   has additional pre-egress checks.
3. [`request_review`](../../backend/app/reviews/provider.py#L93) screens the
   serialized input before the authorization and SEC-004 reservation callback,
   then sends a single HTTPS POST. The service releases any acquired active
   slot in its `finally` path. An attempt charged at the paid boundary stays
   recorded and prevents automatic replay.
4. A successful response is structurally validated, screened and checked against
   changed lines and the review commit before findings and Completed status are
   saved atomically. The 401 took the HTTP failure branch before response
   validation. The worker persisted Failed and the `provider` error code.
   The [inbox route](../../backend/app/reviews/routes.py#L73) maps that code to the
   controlled message in [`results.py`](../../backend/app/reviews/results.py#L21).

## Root cause and runtime evidence

The production worker received **HTTP 401 from OpenAI's Responses endpoint**.
This establishes an authentication rejection during the request. The upstream
error code, response body and request ID were discarded by the deployed adapter.
A revoked or invalid key, a project or organization mismatch, and missing
endpoint permissions remain possible. The 401 supplies no evidence of a billing
or quota problem, malformed schema, context-window rejection or provider outage.
See the [OpenAI error codes guide](https://developers.openai.com/api/docs/guides/error-codes).

| Time in America/Chicago (CST) | Observed evidence |
| --- | --- |
| Nov 10, 2026, 5:55:30 p.m. | Worker logged HTTP 200 from the same endpoint. |
| Nov 10, 2026, 5:55:31 p.m. | Worker logged completion for review `cda6eec0-773b-4f16-bbce-46860f6a3b3b`. |
| Nov 11, 2026, 11:03:11 p.m. | Render's worker deployment detail showed the REQ-004 merge `42b5842` deployed. |
| Nov 11, 2026, 11:17:54 p.m. | FastAPI logged HTTP 202 for `POST /api/webhooks/github`. Celery received task `767cd888-d433-4b83-8c1b-0c256bb953b8` in the same second. |
| Nov 11, 2026, 11:17:57 p.m. | The worker logged HTTP 401, then `error_category=provider` for review `32cf9aea-30a1-4bc5-ae48-86280fc05a76`, and the same Celery task raised the controlled error. |

The failed inbox card and worker error agree with the timing and category.
The retained provider search showed one 401 and the visible inbox showed one card
with the generic provider message. The inbox UI did not expose the review UUID,
and the FastAPI access log did not include the repository ID, PR number or SHA.
The linkage from the UI card to the worker review UUID is therefore indirect.
Separate worker failures with `authorization` and `context` categories appeared
in the same log window. Sources are the authenticated [Render worker logs](https://dashboard.render.com/worker/srv-db4760942hec73abgce0/logs),
[worker deploys](https://dashboard.render.com/worker/srv-db4760942hec73abgce0/deploys),
and [FastAPI logs](https://dashboard.render.com/web/srv-db3uliui0phs73ebuft0/logs).

## Historical regression analysis

The checkout started clean on `main` at `42b5842`. No applicable `AGENTS.md`
was found. Git log, diffs and blame covered the provider, worker, configuration,
service, screening, quotas and error mapping. Isolated `git archive` snapshots
contained only tracked backend files. Each ran its own `tests/test_review_processing.py`
with the local dependency environment, synthetic settings, temporary SQLite and
mocked HTTP. The test ran independently of the branch and deployed credentials.

| Milestone | Feature commit | Render merge revision | Relevant change | Historical tests |
| --- | --- | --- | --- | --- |
| Validated review processing | `d0a4041` | `7a9e909` | Introduced the direct HTTPX Responses request and the generic mapping for every non-200 response or transport error. | 21 passed |
| SEC-002 | `a956cf5` | `b80a0ee` | Added live GitHub user/installation authorization and revocation checks. Provider request code stayed the same. | 21 passed |
| SEC-003 | `25fad94` | `20e7268` | Screens decoded input and validated output. Screening failures have their own category. The structured response schema stayed the same. | 21 passed |
| SEC-004 | `5f46910` | `15e4912` | Added durable paid-attempt accounting, quota admission, slot release and dispatch recovery. Denial occurs before the HTTP request. | 21 passed |
| REQ-002 | `854cad7` | `382faf6` | Added evaluator usage reporting and kept the existing 6,000 output cap as a constant. The production request still uses the same cap. | 21 passed |
| REQ-003 | `775f56c` | `6a709d8` | Bounded Redis result-backend retries and added real-service test coverage. The OpenAI request stayed the same. | 21 passed |
| REQ-004 | `2c36554` | `42b5842` | Added opt-in supplemental input, instructions and provenance. The endpoint, bearer auth, model setting and review output schema stayed the same. | 21 passed |

The latest production completion visible in the inspected window was under
SEC-004 (`15e4912`), after its deploy and before REQ-002 was merged.
Render recorded successful deploys for later milestones. Those deploy records
establish rollout, while the REQ-002 evaluation and REQ-003 verification
reports describe isolated tests. No later successful production AI review
appeared in the inspected logs. The first observed 401 was on `42b5842`.
Neither the deployment timeline nor mocked history establishes a commit that
introduced the credential rejection. Git blame does identify `d0a4041` as the
source of the diagnostic gap, which affected every later version and both modes.

## OpenAI configuration and mode compatibility

[`get_review_ai_settings`](../../backend/app/config.py#L147) reads
`OPENAI_API_KEY`, `OPENAI_REVIEW_MODEL` and `OPENAI_REVIEW_TIMEOUT_SECONDS`
from the worker environment or backend dotenv, with process variables taking
precedence. The local dotenv selects `gpt-6.1-sol`. The live model, credential
state and timeout were not established. The worker reached the HTTP call, so
the application's missing-configuration check had passed.

There is no OpenAI SDK initialization. The adapter uses HTTPX 0.28.1 with a
60-second default timeout, configurable from 1 to 120 seconds. HTTPX applies
this to network operations. Celery has 270-second soft and 300-second hard task
limits. A timeout adjustment would not address the observed 401.

The request uses `/v1/responses`, `store: false`, string input and instructions,
`max_output_tokens: 6000`, and strict `text.format` JSON Schema. OpenAI documents
the operation and Structured Outputs support for the local model, with a
1,050,000-token context window and a 128,000-token output limit. Account access
and acceptance of the exact payload under the deployed settings remain
unverified. [Responses API reference](https://developers.openai.com/api/reference/resources/responses/methods/create)
· [GPT-6.1 Sol model reference](https://developers.openai.com/api/docs/models/gpt-6.1-sol)
· [Structured Outputs guide](https://developers.openai.com/api/docs/guides/structured-outputs?api-mode=responses)

Diff-only is the default. The base screened JSON has an 80,000-byte ceiling.
Repository-aware mode supplies screened, ranked excerpts as additional JSON
and applies a separate conservative byte-based token budget to supplemental
input. If retrieval cannot produce usable excerpts, the worker records the
fallback and uses the diff prompt. Both modes share the transport and
authentication. The affected review's mode is unknown.

## Fix implemented

The provider now reports sanitized diagnostics to the worker for rejected
responses and HTTPX failures. The worker logs the review UUID, controlled
category, HTTP status, allowlisted upstream code and parameter, and a request
ID only when it matches the expected format. The adapter inspects at most
16 KiB of error body and drops unfamiliar fields and free text. Missing,
oversized or invalid error bodies still yield a status-based diagnostic.
Output and screening failures retain their separate categories. The persisted
error, frontend text, request format, model and paid retry behavior are
preserved. The patch addresses observability. Resolving the 401 requires
correcting the worker's OpenAI authentication.

## Configuration and deployment

In Render, verify that the **background worker's** `OPENAI_API_KEY` is active
for the intended OpenAI project and can call the Responses endpoint. If the
key is invalid or revoked, replace it with an active project key. If the key
is restricted, verify the endpoint permission and project assignment. Verify
the intended deployed model in the same service without revealing the key.
The evidence does not identify a required model, timeout or billing change.

Restart or redeploy the Render worker after correcting its environment.
Redeploy that worker to activate the diagnostics patch. The API does not need
a separate redeploy for either change. No migrations are required.

For live verification, obtain explicit approval for one synthetic review with
no private source, then use the actual worker configuration to exercise the
same Responses operation. Confirm HTTP 200, a valid structured response and a
new Completed review. Correlate any repeat rejection by review UUID and
provider request ID when available. Avoid replaying an existing paid attempt.

## Regression tests and final verification

- Final backend run with `python -m pytest -q -m 'not performance' -rs` from
  `backend/` produced **519 passed, 3 skipped, 7 deselected**. The three
  skips required disposable PostgreSQL. Seven opt-in performance cases
  were deselected. The sandbox could not access the Docker daemon.
- The [401 regression](../../backend/tests/test_review_processing.py#L186)
  failed against archived `42b5842` because it recorded only the generic
  category. It passes with the diagnostics patch. The mocked code
  `invalid_api_key` is a test fixture. The production response code is unknown.
  Other mocks covered HTTP 400 schema and parameter errors, HTTP 404 model
  access, HTTP 429 rate and quota cases, HTTP 503, timeouts, and oversized
  or malformed error bodies. Tests checked that internal metadata never
  surfaced in the persisted error or logs as free text.
- The [embedded Celery worker test](../../backend/tests/test_review_processing.py#L231)
  used a memory broker, temporary SQLite, and mocked GitHub and OpenAI.
  A queued review completed with a persisted finding through the actual
  registered task. The synthetic workflow reproduces the observed HTTP status
  without accessing the original PR's source.
- The same backend run covered SEC-002 grant checks, SEC-003 synthetic secret
  redaction and failure handling, SEC-004 slot release and paid-attempt
  replay prevention, and REQ-004 diff-only, fallback, and repository-aware
  request and provenance checks. Those tests validate the local worker
  pipeline and request shape.

The worker's live 401 is established. The exact OpenAI authentication reason,
the deployed model and timeout, the direct PR-to-review-ID binding, and
production recovery after credential correction remain unverified. No paid
requests, production test writes, configuration changes, migrations or deploys
were performed during this investigation.
