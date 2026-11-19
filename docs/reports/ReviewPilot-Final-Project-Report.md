# ReviewPilot — Final Project Implementation, AI Governance, and Testing Report

*MIS-7623 group project · November 16, 2026*

## 1. Project overview

ReviewPilot is a web application that gives GitHub teams an automated first look at proposed code changes. Manual review takes time, and reviewers often have to examine other parts of a project to understand the effect of a change. ReviewPilot is designed for repository owners, team leads, developers, and small teams reviewing contributions from people and AI coding agents. It flags potential bugs, security concerns, reliability issues, and missing tests so a human reviewer can decide what deserves attention before a pull request is merged.

The original *AI Code Review Assistant Project Proposal* (pp. 1–6, 8) and *Requirements Analysis and Initial SRS* (pp. 2–6, 14–17) set out the intended workflow: watch authorized repositories, review changes with relevant context, independently check selected findings, and share results through a dashboard and email. Technology options in those documents were proposals. This report uses the [repository requirements](../project_requirements.pdf), [initial gap analysis and backlog](../requirements/REQ-001-gap-analysis.md), current implementation, and executed tests to assess delivery. ReviewPilot is a functioning course-project prototype, with strong local regression evidence and open release gates.

## 2. Implemented features

### 2.1 Previously existing features

**GitHub connection and repository monitoring.** After signing in to ReviewPilot, users connect their GitHub account and authorize the ReviewPilot GitHub App. They select which eligible repositories to monitor and save that selection. This establishes both the scope of automatic review and the user's relationship to the repositories. Earlier hosted browser testing observed an existing connection, authorized repositories, and saved monitoring selections after refresh.

**Signed pull-request notifications and background dispatch.** GitHub sends ReviewPilot an event when a qualifying pull request is opened, updated, or reopened. ReviewPilot verifies that the event came from GitHub, checks eligibility, and schedules the review in the background. Users can leave the dashboard while processing continues. Authenticating the event prevents untrusted notifications from triggering review work. One historical hosted test verified delivery through background processing after a routing correction; the worker at that time did not perform AI analysis.

### 2.2 Newly implemented features

The latest development phase turned the monitoring and processing foundation into a review workflow. The analysis is tied to the exact pull-request version. When repository context is enabled, ReviewPilot can add selected source, guidance, test, or dependency excerpts from that version. This gives the model a better chance to interpret changes in context, although the team has not measured whether it improves live model accuracy. Analysis of the changed lines alone remains the default and is the fallback when suitable context is unavailable.

The dashboard presents findings in order of severity and shows what the AI observed, why it might matter, and what the reviewer can do next. Where supported, the report links to the exact lines reviewed. Reviewers can inspect earlier versions, follow a retry back to its original attempt, and record their own decisions without changing the AI's findings. Distinct status labels help users tell a completed review with no findings from a failed review, a usable but partial review, or an older result without confirmed analysis.

| Feature | Existing or New | Description | User Benefit | Status |
| --- | --- | --- | --- | --- |
| GitHub connection and monitoring | Existing | Connect GitHub and choose authorized repositories. | Review only selected projects. | Implemented; local tests passed and existing hosted setup was observed. |
| Signed events and background dispatch | Existing | Authenticate GitHub events and queue eligible reviews. | Processing continues with the browser closed. | Implemented; historical hosted dispatch observed; current isolated tests passed. |
| AI review and repository context | New | Analyze changes at a specific version, optionally adding selected related excerpts. | Get an initial review focused on issues in context. | Implemented; simulated provider and context tests passed. Live quality and the benefit of context are unmeasured. |
| Independent validation | New | Match separate tool evidence to findings and show when checks are unavailable. | Distinguish a suggestion from one supported by an independent check. | Evidence handling tested with simulated results. No approved execution environment is available; real checks remain blocked. |
| Detailed review reports | New | Show category, severity, location, explanation, evidence, potential impact, suggested action, and available confidence and validation details. | Prioritize and investigate findings using the reviewed version. | Current report behavior passed local tests. Historical rows can lack newer fields. |
| Retry, recovery, and partial results | New | Let authorized users retry eligible failures as separate linked attempts. Retry selected temporary failures automatically, check for missed events, and preserve usable findings if required validation cannot finish. | Recover from interruptions and retain earlier evidence. | Local and selected disposable service tests passed. Manual retry requires current access, an eligible open pull request, and available capacity; full hosted recovery is unverified. |
| Searchable history and version tracking | New | Search or filter authorized reviews, distinguish current and previous versions, open related attempts, and export a selected report. | See which proposed changes a finding refers to. | Local regression and synthetic browser checks passed for selected journeys; current hosted coverage is incomplete. |
| Human review decisions | New | Acknowledge, dismiss, escalate, resolve, or reopen findings where permitted. Preserve the reviewer, time, and applicable rationale. | Keep follow-up decisions visible and attributable. | Local and disposable database tests passed, including conflicting edits. |
| Branch and language policies | New | Pause monitoring or limit admission by target branch and languages identified in changed source. | Avoid reviewing changes outside the team's priorities. | Local policy and interface tests passed. Language filtering does not establish analysis or validation quality in each language. |
| Privacy and governance controls | New | Check current access, screen sensitive data, record scoped events, and support privileged retention preview and controlled deletion. | Limit disclosure and make review data handling traceable. | Local and disposable tests passed. No approved retention policy is active in the evidence; automatic deletion defaults to off. |
| Email notifications | New | Send an opted-in user a short status and protected link for Completed, Partial, or terminal Failed reviews. | Learn a review outcome without keeping the dashboard open. | Implemented and verified with the mock provider. Real email delivery is unverified. |

Implementation evidence: [review processing](../review-processing.md), [repository context](../requirements/REQ-004-implementation-report.md), [manual retry](../requirements/REQ-004A-manual-review-trigger.md), [reports](../requirements/REQ-005-implementation-report.md), [validation](../requirements/REQ-006-implementation-report.md), [recovery](../requirements/REQ-007-implementation-report.md), [history and decisions](../requirements/REQ-008-implementation-report.md), [monitoring policies](../requirements/REQ-009-implementation-report.md), [data governance](../requirements/REQ-010-implementation-report.md), and [notifications](../requirements/REQ-011-implementation-report.md).

## 3. AI governance

### 3.1 Human oversight and accountability

A finding is advice. ReviewPilot does not automatically approve, reject, merge, or change a pull request. A reviewer can inspect the cited lines, assess the evidence, acknowledge a finding, dismiss it with a reason, or escalate it for follow-up. The decision history records who acted and when. It gives the team an explanation for its decisions while leaving final authority over the pull request with people in GitHub.

### 3.2 Reliability and accuracy

AI can flag a problem that is not there or miss a real one. Severity describes potential impact; the displayed confidence is the model's estimate, not a measured probability that the finding is correct. ReviewPilot checks that findings follow the expected format and point to eligible lines in the requested version. Those checks catch malformed or misplaced findings. They do not establish that a finding is true.

Selected findings can be compared against separate evidence from an automated check, when one is available. Simulated tests verified how ReviewPilot displays matching evidence, missing coverage, and explicitly supplied opposing evidence. No approved environment currently runs those checks on reviewed code. A finding without independent evidence remains a suggestion, and even a finding with supporting evidence requires judgment about what the tool actually checked.

### 3.3 Data privacy and confidentiality

ReviewPilot checks current GitHub permission before exposing protected history and before sending review material to the AI provider. Disconnecting clears stored connection credentials and disables selections; loss of access can also block subsequent reads, exports, and processing. ReviewPilot limits external input to bounded changes and selected screened context, and screens outputs before storage and display. This reduces accidental disclosure, but screening can miss secrets. The hosted provider's retention and residency commitments still require separate verification.

Privileged users with current repository access can inspect audit records and preview retention eligibility. A properly authorized operator and an explicitly enabled process can apply an approved policy to eligible application review history. There is no approved default retention duration. Holds, audit survival, and deletion scope require governance decisions. Application deletion does not establish deletion from backups, provider systems, or downloaded exports.

### 3.4 Protection against AI-specific security risks

Repository text can contain instructions that try to steer the model away from the review. ReviewPilot separates that material from its review instructions, does not grant the model tools, and enforces access and review decisions in the application. Tests verified this separation and restricted behavior at the application boundary. Whether a real model can still be induced to give misleading advice has not been measured. Independent code checks also require an isolated runner. The current application declines to run reviewed code without an approved runner; actual isolation has not been verified.

### 3.5 Transparency and auditability

Review reports identify the version, show evidence and validation status where available, and disclose incomplete processing. Review and decision histories let authorized users trace what was analyzed and how people responded. Scoped audit records cover selected security and governance events without storing raw sensitive payloads. Database safeguards protect records from routine changes, but these records are not an independently protected audit archive.

### 3.6 Responsible AI usage and cost control

Monitoring preferences and branch and language rules exclude work a team did not request. Duplicate events and repeat jobs for the same review are suppressed; intake and processing limits cap work. Retry policies allow selected temporary failures to recover while avoiding an automatic repeat of an AI request that may already have been charged. Tests verify work counts and limits; they do not establish a dollar saving or measured cost per review.

| Governance Concern | Risk Addressed | ReviewPilot Safeguard | Verification Status |
| --- | --- | --- | --- |
| Human accountability | AI advice treated as a decision | Advisory findings and attributed decision history. | Local interface, access, and database tests passed. |
| Finding reliability | False alarms, missed issues, or invalid references | Version and location checks; separate confidence and tool evidence indicators. | Format and simulated evidence tested; live accuracy and validation effectiveness unmeasured. |
| Prompt injection | Repository text steers AI or triggers unwanted action | Separate instructions from untrusted text, give the model no tools, and enforce policy outside the model. | Application boundary tested locally; live model behavior unverified. |
| Confidentiality | Sensitive code or credentials exposed | Limit and screen submitted material and reports; keep code and findings out of email. | Local regression passed; provider handling and complete detection are unverified. |
| Current authorization | Revoked users retain access or trigger processing | Recheck current repository access for protected actions and before AI processing. | Isolated and selected database checks passed; hosted revocation and role configuration remain open. |
| Safe execution | Untrusted code runs with access to other data or services | Refuse execution without an approved isolated runner. | Refusal and simulated tool evidence verified; actual isolation blocked. |
| Retention and audit | Data outlives its purpose or actions cannot be traced | Policy preview, scoped access, controlled deletion, and audit history. | Local and disposable database tests passed; no active approved policy established. |
| Resource use | Duplicate or excessive processing creates avoidable cost | Filter, deduplicate, cap work, and restrict retries. | Local and disposable service tests verified controls; live billing unmeasured. |

Together these controls preserve human authority, provide evidence for decisions, and limit what the AI and background services can do. They support responsible operation without establishing regulatory compliance or certification. Sources: [security assessment](../security/SEC-001-security-assessment.md), [authorization](../security/SEC-002-implementation-report.md), [sensitive-data screening](../security/SEC-003-implementation-report.md), [intake and quotas](../security/SEC-004-implementation-report.md), [security regression](../security/SEC-005-security-regression-report.md), and [governance policy](../security/REQ-010-data-governance-policy.md).

## 4. Testing results

### 4.1 Testing overview

Backend tests check review processing, access controls, failures, and record handling. Frontend tests check how people see and interact with results. Integration tests check that components work together, while hosted end-to-end tests can verify a specific journey across external services. Security testing checks whether controls work under defined negative cases. AI quality evaluation asks a different question: whether the findings themselves are useful and correct. The current local reruns used checkout revision `421bc75`, with no live AI, email, or production data. The [November 14 acceptance report](../requirements/REQ-012-final-acceptance-report.md) provides separate service, browser, and evaluation evidence.

### 4.2 Backend testing results

The November 16 run collected 773 tests and finished in 57.26 seconds. The table groups complete test files by primary purpose and counts each case once. Skips were opt-in disposable service tests. Warnings did not cause test failures.

| Testing Category | What Was Tested | Passed | Failed | Skipped / Blocked | Result |
| --- | --- | ---: | ---: | ---: | --- |
| Core application | Authentication, GitHub integration, monitored repositories and policy, signed events, and background setup. | 274 | 0 | 3 | Local checks passed. |
| AI review and evidence | Changed-code analysis with simulated responses, optional context, report structure and visibility, and simulated validation. | 154 | 0 | 0 | Review and evidence handling passed; these are not live quality tests. |
| Security and usage control | Repository access and revocation, sensitive-data screening, duplicate work, and admission limits. | 119 | 0 | 5 | Local safeguards passed. |
| Reliability and integration | Worker outcomes, retries, partial results, missed-event recovery, integrated review paths, and size boundaries. | 98 | 0 | 11 | Local processing and recovery passed. |
| History, governance, and notifications | Version and decision persistence, retention and audit controls, notification eligibility and mock delivery. | 62 | 0 | 7 | Local workflows passed. |
| Evaluation tooling | Fixture handling, scoring and comparison behavior. | 40 | 0 | 0 | Evaluation tooling passed. |
| **Current backend total** | **Isolated default run** | **747** | **0** | **26** | **Passed; opt-in services not rerun.** |
| Archived disposable service selection | Database and broker behavior, worker processing, and performance. | 25 | 1 | 0 | November 14 evidence; 143 deselected. Burst latency test failed. |
| Archived service rerun | Webhook burst retest and database manual-retry concurrency. | 4 | 1 | 0 | November 14 evidence; 31 deselected. Same burst test failed again. |

The current suite shows that expected outcomes and safeguards work under the cases exercised. The [archived runner evidence](../evaluation/REQ-012/test-results.json) records the same 747/0/26 default result and separate disposable runs with real database, broker, and worker services and simulated external responses. Those selections exercised the skipped coverage and overlap the default run and each other; their counts are not added. The [earlier Stage 2 report and logs](../testing/test_report.md) recorded 319 passed and two blocked backend skips on an older version. The checkout contains no GitHub Actions workflow definition; the GitHub Actions lookup returned no pull-request workflow runs for the checkout or acceptance commit. No CI/CD pass is claimed.

### 4.3 Frontend testing results

The current automated run passed 57 tests. Counts are grouped by test file; browser checks have separate scopes and are not included in the automated total.

| Testing Category | What Was Tested | Passed | Failed | Skipped / Blocked | Result |
| --- | --- | ---: | ---: | ---: | --- |
| Navigation and protected requests | Dashboard navigation and metrics, request forwarding, and safe handling of access or upstream errors. | 8 | 0 | 0 | Automated checks passed. |
| GitHub, repositories, and monitoring | Connection callbacks, protected requests, loading and save states, and branch/language editor rules. | 23 | 0 | 0 | Simulated interactions passed, including retries and stale settings. |
| Review results and management | Statuses, findings and validation display, search, versions, export, decisions, and manual retry. | 22 | 0 | 0 | Automated display and interaction checks passed. |
| Application settings | Notification preferences and permission to see governance, audit, and preview controls. | 4 | 0 | 0 | Automated checks passed. |
| **Current frontend total** | **Local automated suite** | **57** | **0** | **0** | **Passed.** |
| Historical hosted browser | Sign-in and sign-out, protected pages, existing monitoring, review states, refresh, and desktop/mobile layout. | 13 | 0 | 6 | October 13 observations on an earlier deployment. |

The November 14 acceptance run also recorded 57 automated frontend passes and a successful production build. Its separate synthetic browser fixture verified keyboard focus and activation for retry, error and queued announcements, a path to the retry attempt, and readable content in a narrow viewport. The earlier hosted checks showed readable findings and distinct loading, failed, and unverified states. These results support specific usability behaviors, but do not cover all keyboard journeys, assistive technology, devices, or protected workflows on the current deployment. See the [browser report](../testing/browser_test_report.md) and [final acceptance evidence](../requirements/REQ-012-final-acceptance-report.md#13-user-experience-and-accessibility).

### 4.4 Integration and end-to-end testing

The [October 12 hosted test](../../reviewpilot_e2e_test_report.md) started with an authenticated account, an existing GitHub installation, and a saved repository selection. The first draft pull-request event went to the wrong destination. After an approved routing correction, one redelivery was accepted, processed by the background worker, and shown once in the dashboard. A signed-out request was denied. This verified the hosted event-to-dashboard path for that case. The worker was still a placeholder, so its completion provided no AI findings. The October 13 browser test observed an existing completed report with two findings, plus failed and unverified rows. It did not trigger a new review or independently reconcile the private pull request with its findings. New connection, monitoring save, and live queue transitions were among the blocked checks.

The [November acceptance runs](../requirements/REQ-012-final-acceptance-report.md#9-performance) completed 60 signed-event reviews across three sizes using disposable database and queue services, real local workers, and simulated GitHub and AI responses. Earlier [Stage 2 integrated checks](../testing/test_report.md) also exercised the persisted findings-to-inbox path with simulated providers. Both November bursts accepted 100 unique reviews and identified 400 duplicates out of 500 requests each. The 95th-percentile acknowledgment times, 1.99 and 1.23 seconds, exceeded the proposed one-second target. The first run also missed the proposed 99th-percentile target; neither reached the later review-broker outage check. Notification recovery did pass a separate test using a real local queue and a mock email provider. Together these results show integration across several parts of the workflow. A complete current hosted journey from new GitHub connection and monitoring save through verified AI findings remains open.

### 4.5 AI review quality evaluation

The [original offline pilot](../evaluation/REQ-002-baseline-report.md) used 25 synthetic pull requests: 18 with seeded defects, three with test gaps, and four clean controls. The [final comparison](../requirements/REQ-012-final-acceptance-report.md#5-comparative-experiment) reused those cases in four modes: changes alone, changes with context, changes with requested validation, and changes with both. Three repeats per mode produced 300 scripted executions. The 150 runs that requested validation reached that stage but could not execute an independent tool.

In each repeat, the scripted answers matched 20 expected issues, missed one, and raised one false alarm. Precision (the share of published findings that matched an expected issue), recall (the share of planted issues found), and F1 (a combined measure) were each 95.2%. The script found 13 of 14 high or critical issues and all three test gaps, and raised an alarm on one of four clean cases. All 25 cases per repeat met the output format and location checks. These scores show that the evaluator can count correct findings, misses, and false alarms consistently. They describe preset answers, and do not measure ReviewPilot's live accuracy. The earlier report's mixed-unit accuracy and false-positive rate are not used for acceptance. Live quality, validation effectiveness, reviewer agreement and acceptance, cost, and any improvement from repository context remain unmeasured. Independent judgment of findings and a separate set of unseen cases are still needed.

### 4.6 Overall testing summary

The current automated runs confirm broad coverage of review processing, access controls, recovery behavior, and the dashboard. Historical hosted checks and disposable service tests add evidence for specific integrations. The two burst failures, untested hosted recovery paths, missing independent validation runner, and lack of adjudicated live model results limit what the team can conclude. Mock email acceptance verifies the notification workflow up to a simulated provider response; no mailbox delivery has been established.

## 5. Current project status and limitations

ReviewPilot has progressed from selecting repositories and queuing work to producing versioned, advisory reviews with human follow-up, recovery, governance, and notifications. The [final acceptance assessment](../requirements/REQ-012-final-acceptance-report.md#21-release-recommendation) recommends against release at this stage. The outstanding evidence is material to using ReviewPilot with private code or relying on it at scale.

| Project Area | Implementation Status | Testing Status | Remaining Limitations |
| --- | --- | --- | --- |
| Core review and dashboard | Implemented, including reports, history, policies, and retries. | Local suites passed; historical hosted coverage is limited. | Verify the current protected journey and broader accessibility. |
| Reliability and scale | Recovery, deduplication, and partial results implemented. | Disposable tests passed selected scenarios; burst acknowledgment missed the proposed target twice. | Recheck burst and queue latency and separately exercise the review-broker outage path. |
| AI quality and validation | AI review and optional context implemented; evidence handling built. | Scripted testing passed; real validation and live quality acceptance blocked. | Approve an isolated runner, live evaluation budget, independent reviewers, and unseen test cases. A historical provider request failure was observed; [hosted recovery was not verified](../debugging/DEBUG-001-ai-provider-request-failure.md). |
| Privacy and governance | Access checks, audit, policy preview, and conditional deletion implemented. | Local and disposable checks passed. | Approve retention, holds, deletion scope, audit lifetime and provider handling; verify hosted roles and revocation. |
| Email | Completed, partial, and failed notifications implemented. | Mock provider only. | Configure an approved sender and provider and verify both provider acceptance and delivery to a test mailbox. |

## 6. Conclusion

ReviewPilot expanded a GitHub monitoring and background-processing foundation into an AI-assisted review workflow with detailed findings, version history, human decisions, recovery, and governance controls. Current backend and frontend regressions passed within their isolated scope. Disposable service and earlier hosted tests show that selected workflow stages operate together, while the performance failures and incomplete hosted, model, validation, and email evidence remain open. The project demonstrates how AI can assist code review while keeping people responsible for decisions; it does not yet establish readiness for production release.
