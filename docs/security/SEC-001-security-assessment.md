# SEC-001 — ReviewPilot security assessment

**Assessment date** November 3, 2026  
**Repository baseline** `edaf4eb`  
**Decision** Hold broader production use with private repositories pending access revocation, AI data controls, abuse limits, and deployment verification.

## 1. Executive Summary

ReviewPilot has useful controls at its main entry points. Clerk sessions receive signature, issuer and expiry checks. GitHub connection setup requires one-time state and checks the GitHub user's installation access and role. Webhooks authenticate the raw body. Database constraints and conditional worker claims reduce duplicate AI calls. Review inputs are bounded, model output is validated, and the worker has no model-driven GitHub write path.

The most consequential gap is authorization after connection. An active local subscription can survive disconnect and GitHub access loss, and the inbox uses that subscription to return private repository metadata and shared review results. The AI worker also sends PR descriptions and patches without a data classification or secret-screening gate. Valid events for distinct commits can incur repeated paid work, while unsigned traffic can consume webhook memory before verification.

The assessment records **0 Critical, 2 High, 6 Medium, 1 Low, and 1 Informational** findings. Start with **SEC-002**, which addresses revocation and current repository entitlement. Run the AI data protection and workload-limit tasks alongside it.

## 2. Assessment Scope and Methodology

Read-only static inspection of the FastAPI routes, Clerk and OIDC adapters, GitHub service, webhook ingestion, SQLAlchemy models and migrations, Redis/Celery configuration, AI request and validation pipeline, and React/Cloudflare Pages API flow. Traced normal and failure paths from entry point to persistence and disclosure, comparing source behavior with the root and component documentation, architecture, and review-processing notes. Severity reflects prerequisites, exposure, impact, and compensating controls. **Confirmed** identifies behavior demonstrated by code. **Potential** identifies a plausible outcome whose occurrence depends on inputs or runtime behavior. **Requires Verification** identifies deployment evidence needed to substantiate exposure. Verification criteria describe future tests.

Framework mapping uses OWASP API1 for object authorization, API2 for token binding, API4 for resource consumption, and API8 for configuration. OWASP LLM01, LLM02, and LLM10 apply to prompt injection, disclosure, and resource consumption. NIST Govern, Map, Measure, and Manage structure the governance recommendations. Least privilege and defense in depth guide recommendations on credentials and downstream enforcement. [OWASP API Security Top 10](https://api-security.owasp.org/editions/2023/en/0x11-t10/), [OWASP GenAI Security Project](https://genai.owasp.org/llm-top-10/), [NIST AI RMF Core](https://airc.nist.gov/airmf-resources/airmf/5-sec-core/).

The root README still describes a scaffold with no application. The architecture and processing notes describe implemented functionality more accurately. The architecture document describes Vercel rewrites, while the tree includes both `frontend/vercel.json` and a dedicated Pages function. The actual live routing remains a deployment question. The architecture's “user-scoped” reports are scoped to locally active subscriptions, which can outlast GitHub entitlement.

The design in `docs/project_requirements.pdf` §§4–6 calls for sanitized context, deterministic finding validation, immutable audit logs, retention/deletion controls, and retry/recovery. The current runtime checks output structure and locations, sends unscreened context, and has no active deterministic analysis tools, durable security event log, or automatic job recovery. The design also describes broader repository context and email delivery. The implemented pipeline uses PR diffs and the dashboard.

## 3. Architecture and Trust Boundaries

```mermaid
flowchart LR
    Browser["Browser and React"] -->|"Session"| Clerk
    Browser -->|"Bearer token"| Pages["Pages API proxy"]
    Pages -->|"HTTPS bearer request"| API["FastAPI"]
    API -->|"JWKS and verified identity"| Clerk
    API <-->|"OAuth exchange and installation metadata"| GitHub
    GitHub -->|"HMAC-authenticated PR event"| API
    API -->|"PR metadata and queued review"| DB[("PostgreSQL")]
    API -->|"Review UUID after commit"| Redis[("Redis / Celery")]
    Redis --> Worker
    Worker <-->|"Claim and persist result"| DB
    Worker <-->|"Installation token, PR metadata, pinned comparison"| GitHub
    Worker -->|"PR title, description, patches and SHAs"| AI["OpenAI Responses"]
    AI -->|"Structured untrusted review"| Worker
    DB -->|"Subscription-scoped reports"| API
    API --> Pages
    Pages --> Browser
```

| Boundary | Data and behavior | Security relevance |
|---|---|---|
| Browser → Pages → API → Clerk | Bearer from Clerk SDK. Pages forwards to a fixed HTTPS origin, strips cookies, rejects redirects/non-JSON and sets no-store. FastAPI maps verified issuer/subject to a local user, with verified-email linking for legacy unbound users. | Bearer theft, cross-client token acceptance, and legacy account linkage. CORS middleware is absent in the registered app. The UI uses same-origin requests and server-side authorization is still required. |
| API ↔ GitHub | Authorization state hash and expiry in DB. OAuth code exchanged server-side. User token verifies identity, installation access and account owner or active org admin. App JWT signs installation operations. App and user tokens remain in process memory in the inspected flow. | Credential scope and continued entitlement after role or repository changes. |
| GitHub → API → DB and Redis | Signed webhook body is parsed in memory. Selected repository and PR metadata, head SHA, delivery identifier and review state persist. Dispatch carries the review UUID only. No raw webhook, PR description, patch or GitHub token is passed as a task argument. Redis also stores task results with configured one-hour expiry. | Pre-authentication memory, event floods, broker integrity, and publish recovery. |
| Worker ↔ GitHub → OpenAI | Worker selects a connected installation associated with an active monitoring row and matching local user. Reads PR metadata and a base/head comparison, then rechecks the snapshot. Review target pins the head; the base comes from GitHub at processing time. The context includes PR title/body, head and base SHA, file paths/status, and unified patches including added, removed and unchanged hunk context. Commit messages, discussion comments, and repository descriptions are outside the serialized context. Source comments inside patches are included. | Confidentiality and indirect prompt injection. Diff retrieval has byte/file limits. The flow neither clones repositories nor fetches full file blobs, although a diff can contain an entire added or deleted file. |
| OpenAI → Worker → DB → Browser | Worker validates output, commit and line references, then atomically stores summary, findings and provenance. Stored free text can contain model-echoed source or secrets. The raw prompt, patch and provider envelope are outside the persistence path. A chunk model exists without an active ingestion path. Inbox returns verified reports and controlled failure text via authenticated API. | Shared results, retained derived content, semantic errors, and human reliance on output. |

## 4. Existing Security Controls

| Security control | Implementation status | Evidence |
|---|---|---|
| Clerk JWT signature, issuer and expiry | Implemented | `backend/app/auth/providers.py:131–162` pins RS256 and issuer, requires exp/sub/sid, checks nbf when supplied, and rejects pending sessions. JWKS is fetched from configured issuer without redirects. |
| Token audience and authorized party | Partially Implemented | `backend/app/auth/providers.py:137–159`, `backend/app/config.py:78–94` enforce configured values. OIDC delegates token validity to HTTPS UserInfo and namespaces identity using configured issuer (`providers.py:41–69`). |
| Protected routes and verified identity | Implemented | `backend/app/auth/dependencies.py:46–116` uses generic 401/503 and issuer/subject synchronization, protecting GitHub, monitoring and review endpoints. Verified email can claim an unbound legacy row. |
| Current repository entitlement | Partially Implemented | `backend/app/repositories/routes.py:47–74` checks installation access for writes. `backend/app/reviews/routes.py:52–75` reads by active subscription without live entitlement. |
| OAuth state and connection proof | Implemented | `backend/app/github/routes.py:114–170`, `backend/app/github/service.py:112–168` use hashed 10-minute state, constant-time comparison, single consumption, app identity and account/role checks. |
| GitHub token least privilege | Partially Implemented | `backend/app/github/service.py:55–58,170–186,202–217` uses short-lived App JWT and fresh ephemeral installation tokens. Minting requests inherit installation scope. Live App grants are unverified. |
| Webhook authentication and validation | Implemented | `backend/app/webhooks/routes.py:39–72`, `backend/app/webhooks/schemas.py:8–44` use HMAC-SHA256, controlled errors, action filtering and typed fields. |
| Replay and duplicate defenses | Partially Implemented | `backend/app/webhooks/service.py:12–75`, `backend/app/models/review.py:20–25`, `backend/app/reviews/tasks.py:32–43` deduplicate by delivery and PR/head and conditionally claim queued work. A queued replay may republish and there is no freshness window. The signature covers the body. Event and delivery headers are outside that MAC, while the PR/head constraint still limits repeat processing of a captured body. |
| AI isolation and validation | Implemented | `backend/app/reviews/provider.py:10–57`, `backend/app/reviews/results.py:28–85`, `backend/app/reviews/service.py:104–124` separate instructions and input, omit tools, cap sizes, reject invalid output, and check commit and finding locations. |
| AI data filtering and aggregate spend limits | Not Implemented | `backend/app/reviews/service.py:59–83,109–110` sends bounded raw context. `backend/app/webhooks/routes.py:25–36` dispatches queued reviews without application-level budgets. |
| SQL parameterization and safe error handling | Partially Implemented | Reviewed request paths use SQLAlchemy expressions and bound values. GitHub routes sanitize validation, webhook errors are fixed, and worker exceptions are controlled. Monitoring routes use default FastAPI validation and DB parameter hiding is not configured in `backend/app/database.py:15–17`. |
| Broker serialization and worker deduplication | Implemented | `backend/app/celery_app.py:9–41` configures JSON only, low prefetch, short socket timeouts and prefork pool disposal. `backend/app/reviews/tasks.py:17–43` validates a UUID and conditionally claims rows. |
| Production TLS, ACLs, key isolation and DB privileges | Not Verified | `backend/app/config.py:24–50,106–135` loads configuration but does not require authenticated certificate-verified transport or attest to runtime roles. |
| Audit and retention | Partially Implemented | Auth failure classes, sanitized worker errors, timestamps and review provenance exist. Connection and subscription changes and webhook failures lack dedicated durable audit events. Disconnect leaves data in place. |

## 5. Security Findings

### SEC-F001 — Private review access can outlive GitHub authorization

- **Finding ID** SEC-F001
- **Title** Private review access can outlive GitHub authorization
- **Category** Authorization / GitHub
- **Severity** High
- **Status** Confirmed
- **Affected Components** `GET /api/reviews`, `GET /api/repositories/monitored`, GitHub callback/disconnect, worker authorization
- **Evidence** `backend/app/reviews/routes.py:52–75` and `backend/app/repositories/routes.py:18–27,47–49` filter by active local subscription. `backend/app/github/routes.py:86–111,151–169,211–223` changes connection state or installation without deactivating those selections. `backend/app/github/service.py:140–168` checks user installation access and role at callback. `backend/app/reviews/service.py:94–106` selects any matching active subscriber's connected installation for a shared repository review.
- **Description** The read path never joins the connection or checks current repository access. Local disconnect, installation reassignment, GitHub role loss, and repository removal can leave an active subscription. Installation health checks establish App access and suspension status, while the user's GitHub role can change independently. Reconnecting the same GitHub identity can also update the installation in place.
- **Attack Scenario** A former organization admin retains their Clerk session and monitoring selection after losing GitHub access. If another authorized subscriber or the existing installation keeps processing the repository, the former admin can retrieve later summaries and findings. Even after local disconnect, the API can return prior private reports and metadata.
- **Impact** Unauthorized access to private repository names, PR titles, commit identifiers, review findings and any sensitive content echoed by the model.
- **Existing Mitigations** Authenticated user ID scoping blocks a user with no local subscription. Installation-level GitHub authorization limits worker retrieval. The initial callback rejects unauthorized GitHub identities.
- **Recommendation** Bind every read and review admission to a current per-user repository grant. Invalidate selections on disconnect or installation replacement. Reconcile installation removal, suspension, repository changes and user entitlements with an explicit maximum freshness interval and fail closed for private data on invalidation or expiry. Check revocation before external transfer and before publishing results.
- **Suggested Implementation Task** SEC-002
- **Verification Criteria** Two synthetic users share a repo. After disconnect, role revocation, repo removal or installation switch, affected user gets neither metadata nor historic/new reports. Authorized peer keeps access. Unrelated users cannot read or alter subscriptions. A revoked in-flight grant cannot independently authorize a new transfer or disclosure.

### SEC-F002 — Private diffs and potential secrets are sent without screening

- **Finding ID** SEC-F002
- **Title** Private diffs and potential secrets are sent without screening
- **Category** AI Security / Source Code Privacy
- **Severity** High
- **Status** Confirmed
- **Affected Components** Diff construction, OpenAI Responses, stored output
- **Evidence** `backend/app/reviews/service.py:59–83,104–110` serializes title, description and unredacted patches, then sends them. `backend/app/reviews/provider.py:23–32` sends that input externally. `backend/app/reviews/results.py:28–62` validates shape and lengths. `backend/app/reviews/tasks.py:54–72` saves free text.
- **Description** Monitoring selection activates processing without a separate private-repository egress policy or a secret screening step. The code can forward source, deleted credentials, PII or proprietary text, and can persist provider echoes in findings and summaries. Actual disclosure of a live credential was not observed.
- **Attack Scenario** A contributor removes an accidentally committed key. The removed line is still included in the diff sent externally. A model response repeats it in an explanation that is saved and shown to subscribers.
- **Impact** External exposure of proprietary code, credentials or personal data and a second copy in persistent reports and backups.
- **Existing Mitigations** Diff-only retrieval, HTTPS, size caps, separate instruction field, no raw prompt persistence on the reviewed path, and `store=false`.
- **Recommendation** Require explicit authorization for eligible private repositories, block sensitive paths and high-confidence secrets before egress, use line-preserving substitutions where policy permits, and screen output before persistence. Document project data settings and the incident response path for leaked credentials.
- **Suggested Implementation Task** SEC-003
- **Verification Criteria** Mock provider receives no synthetic canary from added, deleted or context lines, paths or PR descriptions. Ineligible repositories never trigger an AI request. Output containing a canary is quarantined or sanitized before storage and logs remain free of the canary.

### SEC-F003 — Unbounded intake and aggregate review consumption

- **Finding ID** SEC-F003
- **Title** Unbounded intake and aggregate review consumption
- **Category** API / Webhooks / AI Availability
- **Severity** Medium
- **Status** Confirmed
- **Affected Components** Public webhook, monitoring API, queue, worker and AI project
- **Evidence** `backend/app/webhooks/routes.py:25–36,39–54` buffers the entire body before verification and dispatches queued rows without admission quotas. `backend/app/webhooks/service.py:24–32,64–65` accepts any active subscription and queues distinct PR/head combinations. `backend/app/repositories/schemas.py:8–11` has no list-length cap. `backend/app/repositories/routes.py:30–44,53–69` may scan up to 1,000 GitHub pages while holding a user lock, and `backend/app/github/service.py:177–186` mints a token per page or retry. `backend/app/main.py:8–12` registers routes without application throttling.
- **Description** Per-request AI limits constrain one job. They leave aggregate spend, queue depth, and per-tenant fairness unchecked. Stale monitoring rows can still admit work that the worker rejects. The public webhook consumes memory and HMAC work before the request is rejected.
- **Attack Scenario** An unsigned client floods the direct origin with large bodies if the edge permits them. Separately, a contributor generates valid small PRs or spaced updates with distinct heads, causing repeated worker and provider calls. An authenticated connected user can repeatedly request a repository selection that forces expensive pagination on a large installation.
- **Impact** API or worker exhaustion, database growth, GitHub rate-limit contention, delayed reviews and AI charges.
- **Existing Mitigations** HMAC prevents unsigned processing. Schema bounds some fields, review claims deduplicate individual runs, and requests to the model have per-job caps.
- **Recommendation** Enforce streaming body caps, request timeouts, and route limits at origin and edge. Bound monitoring input and upstream work. Apply per-installation and global admission budgets, queue backpressure, concurrency and spend caps, and optionally coalesce superseded commits.
- **Suggested Implementation Task** SEC-004
- **Verification Criteria** Synthetic oversized/chunked and burst traffic is rejected within memory and latency budgets. Distinct eligible commits respect per-installation and global quotas. Excess traffic in one installation leaves others serviceable. Unreasonable monitoring requests cannot trigger unbounded scans.

### SEC-F004 — Indirect prompt injection can manipulate advisory reports

- **Finding ID** SEC-F004
- **Title** Indirect prompt injection can manipulate advisory reports
- **Category** AI Security / Prompt Injection
- **Severity** Medium
- **Status** Potential
- **Affected Components** GitHub-supplied prompt inputs, review validation and inbox
- **Evidence** `backend/app/reviews/service.py:59–83,109–116` incorporates contributor-influenced metadata and code. `backend/app/reviews/provider.py:10–32` separates instructions from untrusted input. `backend/app/reviews/results.py:39–62` allows a structurally valid empty findings array and bounded free text. `backend/app/reviews/routes.py:42–49,66–74` attests to provenance consistency.
- **Description** Instruction separation reduces exposure. Schema and location checks cannot establish semantic fidelity, detect omitted defects, or determine whether suggested commands are safe. The verified flag indicates a recorded analysis for the reviewed commit.
- **Attack Scenario** A contributor places the supplied ignore-instructions example in a code comment or hides similar instructions in a PR description or filename. A susceptible model can output valid JSON with the correct SHA and zero findings, invent a convincing finding at an allowed line, or quote a different sensitive line from the same context. A reviewer could act on a malicious recommendation. The worker exposes no tools for shell execution, GitHub writes, or retrieving unrelated repositories.
- **Impact** Suppressed findings, misleading remediation, loss of trust in review output and possible exposure of context text.
- **Existing Mitigations** Dedicated instructions, bounded single-PR context, strict result schema, line validation, tool-free request, and plain-text React rendering in `frontend/src/ReviewInbox.tsx:82–91`.
- **Recommendation** Make advisory status and human review explicit. Add synthetic adversarial evaluations with defective and clean baselines, track suppression, fabricated findings and leakage, and gate prompt/model changes on quality thresholds. Treat free text as untrusted at every rendering or export surface.
- **Suggested Implementation Task** SEC-005
- **Verification Criteria** Synthetic injection corpus covers comments, descriptions, names and encoded instructions. Release gates measure detection and leakage against defined thresholds. Payloads cannot create executable UI content or invoke external actions. Zero-findings UI conveys that a human decision is still needed.

### SEC-F005 — GitHub installation tokens inherit broad grants

- **Finding ID** SEC-F005
- **Title** GitHub installation tokens inherit broad grants
- **Category** GitHub / Least Privilege
- **Severity** Medium
- **Status** Confirmed
- **Affected Components** GitHub REST client, API and worker credential scope
- **Evidence** `backend/app/github/service.py:170–186,202–236` mints with an empty JSON body for repository discovery and review retrieval. `backend/app/config.py:24–50` loads an App private key for services that need GitHub. `docs/review-processing.md` identifies Contents and Pull requests read as review prerequisites.
- **Description** Review retrieval needs one repository but the mint request does not narrow repository or permission scope. Callback role checks and fixed service calls limit ordinary access. Actual App permissions and installations are unavailable. The code obtains fresh tokens and does not cache or persist their expiry; GitHub is responsible for expiry enforcement.
- **Attack Scenario** A compromised process or diagnostic system captures a minted review token and uses its remaining validity to read other installation repositories. Write impact would depend on live grants.
- **Impact** Increased blast radius across repositories within the installation. Private-key compromise can extend across installations available to the App.
- **Existing Mitigations** In-memory tokens, short-lived App JWT, fixed HTTPS endpoints, no redirects, repository identity validation, and local owner/admin checks during connection.
- **Recommendation** Restrict worker mints to target repository ID and needed read permissions where supported. Keep repository discovery in the API path and inventory App grants, including any organization membership permission required by callback. Prefer selected repositories and document key ownership and rotation.
- **Suggested Implementation Task** SEC-006
- **Verification Criteria** Mock worker token request identifies exactly one repository and minimal read grants. Separate tests show discovery and callback still work. Deployment evidence confirms actual grants, repository selection, expiry and key access.

### SEC-F006 — Transport and service privilege are deployment-dependent

- **Finding ID** SEC-F006
- **Title** Transport and service privilege are deployment-dependent
- **Category** Redis / PostgreSQL / Secrets
- **Severity** Medium
- **Status** Requires Verification
- **Affected Components** Render API and worker, Redis broker/results, PostgreSQL
- **Evidence** `backend/app/config.py:106–135` permits ordinary `redis://`, does not require Redis authentication, and normalizes DB driver without enforcing TLS mode. `backend/app/celery_app.py:9–29` uses one URL for broker and results. `backend/app/database.py:15–17` uses the configured DB URL for runtime.
- **Description** Repository configuration can accommodate secure deployments but does not enforce one. Runtime network exposure, certificate verification, Redis ACLs, worker isolation, secret scope and DB grants remain unknown. JSON-only Celery serialization reduces unsafe deserialization and still trusts broker publishers.
- **Attack Scenario** If an attacker reaches an unauthenticated Redis service, they can disrupt queues and forge known task messages. A queued UUID remains necessary to claim work and the worker still checks GitHub access. If a runtime DB role has excessive privileges, a stolen credential can expose more data or alter schema and authorization records.
- **Impact** Potential credential interception, unauthorized queue activity, service disruption, disclosure or alteration of persisted data.
- **Existing Mitigations** TLS-capable URL schemes, controlled config errors, UUID parsing, JSON-only serialization and atomic claims.
- **Recommendation** Verify certificate-validated TLS, private networking, Redis ACLs, independently scoped service credentials and separate runtime/migration DB roles. Keep OpenAI credentials on the worker, Clerk secret on the API, and rotate shared keys through managed secret storage.
- **Suggested Implementation Task** SEC-007
- **Verification Criteria** Sanitized configuration evidence establishes transport verification, network isolation and least-privilege grants. Staging connections fail with invalid certificates or missing credentials. Runtime roles lack migration privileges and the public API lacks the AI key.

### SEC-F007 — Queue delivery and worker crashes can strand reviews

- **Finding ID** SEC-F007
- **Title** Queue delivery and worker crashes can strand reviews
- **Category** Background Processing / Availability
- **Severity** Medium
- **Status** Confirmed
- **Affected Components** Webhook dispatch, Redis, Celery worker, review lifecycle
- **Evidence** `backend/app/webhooks/service.py:63–75` commits before `backend/app/webhooks/routes.py:25–36` attempts publish. `backend/app/celery_app.py:20–28` disables publish retries and sets socket timeouts without an application task time limit. `backend/app/reviews/tasks.py:17–43,75–91` claims once and records controlled failure if able.
- **Description** A failed publish can leave a committed Queued row until redelivery. A worker crash after claiming or a DB outage during failure recording can leave Running indefinitely. Component timeouts limit individual network operations. A task deadline and recovery lease are absent.
- **Attack Scenario** During a broker outage or induced worker saturation, legitimate reviews are accepted into the database but never process. A later duplicate worker message skips a stranded Running row.
- **Impact** Review outages and ambiguous backlog. A blind recovery can repeat a paid provider call after an uncertain previous outcome.
- **Existing Mitigations** Durable row before publish, safe queued redelivery, conditional claim, controlled failure states and atomic result commit.
- **Recommendation** Add durable dispatch reconciliation or outbox, time-bounded leases and worker deadlines, and an operator recovery path with capped retries, backoff and provider-call reconciliation.
- **Suggested Implementation Task** SEC-008
- **Verification Criteria** Fault injection for publish failure, worker termination and database outage converges to a recoverable state. Duplicate messages never create duplicate completions. Uncertain provider calls follow an explicit policy and retries obey budgets.

### SEC-F008 — Clerk client binding can be disabled by configuration

- **Finding ID** SEC-F008
- **Title** Clerk client binding can be disabled by configuration
- **Category** Authentication
- **Severity** Medium
- **Status** Potential
- **Affected Components** Clerk adapter and legacy user mapping
- **Evidence** `backend/app/config.py:64–94` accepts empty authorized parties and no audience. `backend/app/auth/providers.py:131–166` conditionally verifies these claims. `backend/app/auth/dependencies.py:63–91` links an unbound verified-email row.
- **Description** With both values unset, identity is bound to the issuer and session but lacks an additional app/client boundary. Cross-client acceptance depends on tenant layout, token issuance and live settings. Verified-email linkage also deserves explicit migration review where old accounts have repository grants.
- **Attack Scenario** A valid token from an unintended client in the same Clerk instance reaches ReviewPilot and satisfies issuer and session checks. Impact depends on the token's subject and whether that identity already owns or can link to a local account.
- **Impact** Unintended API access across clients sharing an issuer, with possible exposure of account data. No signature bypass was identified.
- **Existing Mitigations** RS256, trusted issuer, expiration, session ID, pending-state rejection, verified email, bound-subject conflict checks and optional audience/party policy.
- **Recommendation** Require a production client-binding policy. Configure exact authorized origins and validate audience when the token contract supports it. Review any unbound legacy account grants and require a controlled linking process for privileged rows.
- **Suggested Implementation Task** SEC-009
- **Verification Criteria** Startup fails when required production binding is absent. Synthetic wrong-issuer, expired, wrong-party and wrong-audience tokens fail as applicable. Verified email cannot claim another bound account. Legitimate Clerk sessions continue to work.

### SEC-F009 — Audit coverage and error redaction are incomplete

- **Finding ID** SEC-F009
- **Title** Audit coverage and error redaction are incomplete
- **Category** Logging / Monitoring / API
- **Severity** Low
- **Status** Confirmed
- **Affected Components** FastAPI routes, SQLAlchemy, Celery and observability
- **Evidence** `backend/app/auth/dependencies.py:95–109` logs invalid-token classes. `backend/app/github/routes.py:25–36,133–170,211–223`, `backend/app/repositories/routes.py:47–117`, and `backend/app/webhooks/routes.py:39–72` have no dedicated audit writes for lifecycle or verification outcomes. `backend/app/database.py:15–17` does not hide SQL parameters. The monitoring router has no safe validation wrapper. `backend/app/reviews/tasks.py:75–91` controls worker exception text.
- **Description** Review state and provenance support review traceability. Operational investigation lacks a structured record of who changed connections or selections, why authorization failed, and how webhook and AI incidents correlate. Default request validation can echo caller input, and unhandled API DB errors can include bound metadata in exception diagnostics depending on runtime logging.
- **Attack Scenario** Someone using a stolen session changes repository monitoring. Operators cannot reliably reconstruct the actor, affected selection and timing from durable application events. An API database failure can surface private metadata in logs if full exceptions are captured.
- **Impact** Slower detection and investigation, with conditional disclosure through diagnostics. No raw source logging was found in the reviewed worker path.
- **Existing Mitigations** Sanitized GitHub validation, generic auth/webhook errors, controlled task failure codes and stored provenance.
- **Recommendation** Emit structured actor, event, outcome and internal resource IDs, correlation IDs, duration and aggregate usage. Hide SQL parameters, normalize public validation errors, and scrub proxy, worker and APM telemetry. Alert on verification failures, revocations, queue age, failure rates and spend.
- **Suggested Implementation Task** SEC-010
- **Verification Criteria** Synthetic connection changes, rejected webhooks, provider failures and stuck jobs produce expected correlated events and alerts. Logs, traces and errors omit canary tokens, request bodies, source, prompts and raw provider responses.

### SEC-F010 — Data lifecycle and AI governance need an operating policy

- **Finding ID** SEC-F010
- **Title** Data lifecycle and AI governance need an operating policy
- **Category** Governance / Data Lifecycle
- **Severity** Informational
- **Status** Confirmed
- **Affected Components** Stored review history, GitHub connection metadata, provider project and backups
- **Evidence** `backend/app/github/routes.py:86–91,211–223` disconnects locally and leaves review records in place. `backend/app/repositories/routes.py:107–109` deletes monitoring selections while preserving shared reports. `backend/app/reviews/tasks.py:59–72` stores results and provenance. No runtime purge or subject/tenant deletion workflow was found in the inspected routes and worker.
- **Description** Review and metadata retention, backups, provider data handling and deletion need documented ownership and enforceable behavior. An application feature gap does not establish the absence of an organizational policy or managed-service controls.
- **Attack Scenario** A repository owner offboards and expects deletion. Shared reports and backup copies can outlive monitoring and remain accessible to operators with database access or become visible to another later-authorized subscriber under the current shared-history design.
- **Impact** Unclear retention obligations, unnecessary sensitive data accumulation, and ambiguous offboarding expectations.
- **Existing Mitigations** Raw diff is transient in the active path, Redis results expire, and the request disables provider application-state storage through `store=false`.
- **Recommendation** Assign an owner, inventory data and retention across stores, document deletion and backup expiration, distinguish disconnect from erasure, and establish private-data approval, model-change and incident processes.
- **Suggested Implementation Task** SEC-011
- **Verification Criteria** Approved retention schedule covers metadata, derived content, Redis, logs, provider and backups. Synthetic offboarding demonstrates revocation, time-bound deletion or explicitly justified shared retention, and recorded operator actions.

## 6. Risk Prioritization Matrix

P0 is a private-repository rollout gate. P1 is hardening work scheduled before expansion or soon after the immediate gates based on exposure. P2 is planned capability work. Effort is relative to this codebase. Likelihood estimates assume publicly reachable API and GitHub contributors able to open or update monitored PRs. Cloud isolation, spend caps, and retention settings can change realized risk.

| Finding ID | Finding | Severity | Likelihood | Impact | Priority | Effort |
|---|---|---|---|---|---|---|
| SEC-F001 | Stale private repository entitlement | High | High when access changes | High | P0 | Medium |
| SEC-F002 | Unscreened external AI input and output | High | Medium, dependent on PR data | High | P0 | Medium |
| SEC-F003 | Intake and aggregate resource abuse | Medium | Medium, edge limits unverified | High | P0 | Medium |
| SEC-F004 | Prompt injection manipulates reports | Medium | Medium, model-dependent | Medium | P1 | Medium |
| SEC-F005 | Broad installation tokens | Medium | Low, requires credential access | High | P1 | Low–Medium |
| SEC-F006 | Deployment-dependent transport and privilege | Medium | Unknown | High | P0 verification | Low–Medium |
| SEC-F007 | Stranded review jobs | Medium | Medium during outages | Medium | P1 | Medium |
| SEC-F008 | Optional Clerk client binding | Medium | Low–Unknown | Medium | P1 | Low |
| SEC-F009 | Limited audit and diagnostic redaction | Low | Medium | Low–Medium | P1 | Low–Medium |
| SEC-F010 | Data lifecycle governance | Informational | Depends on operating policy | Medium | P1 policy / P2 automation | Medium |

No Critical issue was substantiated by static evidence. The High findings concern confirmed authorization and data handling paths. Observed impact in production, private repo volume, model susceptibility, and exact infrastructure safeguards remain unverified.

## 7. AI Security Governance Assessment

- **Govern** Assign ownership for provider approval, secret response, data processing terms, model selection, budget and rollout. Use worker-specific project credentials. Document applicable training opt-in, abuse-monitoring retention, residency and deletion obligations before onboarding sensitive repositories.
- **Map** Treat code, source comments, PR metadata, and provider output as untrusted across each boundary. Review authorization to transmit each repository separately from GitHub installation access. Identify deleted code and generated output as sensitive data. The provider key is in the request authorization header and outside model context.
- **Measure** Record prompt/policy version, model identifier, evaluated commit, outcome, request duration and token usage without retaining raw prompts by default. Existing provenance records model, response ID, SHAs, context hash and counts. It lacks explicit prompt revision and usage accounting. Evaluate suppression, fabrication and leakage using synthetic fixtures and known defects.
- **Manage** Keep the result advisory, display its diff scope and provenance meaning, and preserve human control over merge decisions and actions. Use versioned approval and rollback for model changes, release gates for evaluation, and alerts for usage, queue health and sensitive output.

OpenAI documents that API data is excluded from training by default unless customers opt in. Default abuse monitoring can retain content for up to 30 days, subject to documented exceptions. `store=false` addresses Responses application state. Zero Data Retention and Modified Abuse Monitoring are separate controls subject to eligibility and configuration. ReviewPilot's project settings and terms were unavailable. [OpenAI API data controls](https://developers.openai.com/api/docs/guides/your-data).

## 8. Recommended Remediation Roadmap

### Phase 1 — Immediate security improvements

| Task | Description | Priority | Dependencies | Acceptance criteria |
|---|---|---|---|---|
| SEC-002 | Enforce revocable per-user GitHub repository grants for reads and work admission | P0 | GitHub entitlement model and event/refresh contract | SEC-F001 test matrix passes for disconnect, revocation, installation switch, shared history and in-flight work. |
| SEC-003 | Gate private source transfer, screen inputs and outputs, verify provider controls | P0 | Repository owner approval, data classification and provider project owner | Unauthorized repos produce zero outbound calls. Synthetic secrets never cross blocked boundaries or persist in results. Provider settings are recorded. |
| SEC-004 | Enforce ingress bounds, fairness and provider budgets | P0 | Origin/edge owner and provider usage limits | Chunked limits, queue/backpressure, per-installation quotas and global cost ceilings pass synthetic load verification. |
| SEC-007 | Verify and enforce transport, network and role controls | P0 | Render, Redis, PostgreSQL and secret store administrators | TLS, ACLs, role grants and secret segmentation verified with sanitized evidence and staging denial tests. |

### Phase 2 — Security hardening

| Task | Description | Priority | Dependencies | Acceptance criteria |
|---|---|---|---|---|
| SEC-005 | Define advisory UX and establish prompt/model evaluation baseline | P1 | SEC-003 synthetic fixtures and review policy | Advisory labels and injection/reliability baseline accepted by project owner. |
| SEC-006 | Restrict GitHub worker token scope and inventory App grants | P1 | GitHub App administrator | Token scope tests and live grant inventory meet SEC-F005 criteria. |
| SEC-008 | Reconcile lost publishes and recover stranded jobs | P1 | SEC-004 quotas and review lifecycle policy | Failure scenarios converge within a defined service objective without duplicate completion. |
| SEC-009 | Require production token binding and review legacy linkage | P1 | Clerk instance settings and token contract | Cross-client, malformed, expired and legacy-account cases pass. |
| SEC-010 | Add security audit events, redaction and operational alerts | P1 | Logging owner and agreed safe event schema | Correlated security events and incident alerts verified with redaction canaries. |
| SEC-011 | Approve retention and provider governance, implement offboarding policy | P1 policy / P2 automation | SEC-002, SEC-003 and service owners | Documented retention, backup and deletion rules with a synthetic offboarding exercise. |

### Phase 3 — Advanced security capabilities

| Task | Description | Priority | Dependencies | Acceptance criteria |
|---|---|---|---|---|
| SEC-012 | Automate dependency review, secret scanning and security regression gates | P2 | CI workflow, SEC-002 through SEC-010 controls | CI flags vulnerable dependencies, seeded secret fixtures, authorization and abuse regressions with actionable output. |
| SEC-013 | Gate model/prompt changes with versioned adversarial and quality evaluation | P2 | SEC-005 baseline and SEC-010 telemetry | Model/prompt versions are reproducible and meet defined leakage, suppression and false-positive thresholds before rollout. |

## 9. Assessment Limitations

- Static assessment only. No application startup, tests, penetration testing, production DB access, model calls or live GitHub integration requests. Attack scenarios and verification criteria are reasoned from code.
- Live GitHub App permissions, event subscriptions, installation selections, callback registration, and actual Clerk token and origin settings were unavailable.
- Render, Redis, Neon and Cloudflare network posture, certificate enforcement, database roles, edge limits, service isolation, backup policy, alerting and telemetry redaction were unavailable.
- OpenAI project settings, contract, residency, training opt-in, actual retention, model behavior and enforced quotas were unavailable. Public provider documentation informs the conditional assessment.
- Requirements pins and the frontend lockfile establish declared dependencies. This review did not resolve the production package inventory or run an advisory scan. No active CI workflow is tracked under `.github/workflows/`.
- No runtime evidence establishes credential leakage, successful injection, cross-tenant incidents or cloud misconfiguration. Source findings use repository-relative paths and line numbers for the baseline.

## 10. Final Assessment

ReviewPilot has a sound foundation in signed event intake, verified identity, bounded diff retrieval, structured AI output and atomic review completion. Broader use with private repositories should wait until GitHub entitlement governs every read, sensitive diff content is controlled before provider transfer, and intake, spend and production transport safeguards are verified. SEC-002 is the first implementation task because a previously authorized user can otherwise retain access to private repository information through the inbox.
