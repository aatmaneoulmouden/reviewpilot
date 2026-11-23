# Stage 2 test execution

## GitHub Actions CI

[CI](../../.github/workflows/ci.yml) runs two independent jobs on pushes to
`main` (including merges), pull requests targeting `main`, and manual dispatches.
The backend uses Python 3.14, matching the existing development virtual
environment, installs `backend/requirements.txt`, and runs `python -m pytest -q -rs`.
The frontend uses Node 24, matching the development runtime and satisfying the
lockfile's Node engine requirements, installs with `npm ci --no-audit --no-fund`,
and runs `npm test`. Pip and npm download caches are keyed by their dependency
manifests. Either job failing makes the workflow fail; neither depends on the other.

No repository secrets or service containers are required. Backend tests replace
application configuration, block external network connections, and use SQLite
and mocked HTTP/services. The loopback database/Redis URLs contain synthetic
credentials only. PostgreSQL security tests and performance workloads retain
their existing opt-in skips, reported by pytest; this workflow does not certify
those workloads. The frontend reads the committed synthetic
`evidence/inbox-response.json` fixture, so it can run without the backend job.
The workflow pins official Actions to immutable commits, grants read-only
repository access, disables persisted checkout
credentials, limits each job to ten minutes, and cancels superseded runs on the
same ref.

To verify on GitHub:

1. Push the workflow on a branch and open a pull request targeting `main`.
   In the PR's **Checks** tab, confirm **Backend tests** and **Frontend tests**
   both run. Open their logs to inspect dependency installation, test totals,
   and the backend's explicit skip reasons.
2. After merging, open the repository's **Actions → CI** page and confirm a
   successful run for the merge commit on `main`.
3. Once the workflow exists on the default branch, select **Run workflow** on
   that page, choose a branch, and confirm both jobs complete successfully.
4. A failed test command must produce a red job and failed workflow. If merge
   blocking is desired, configure both named checks as required checks in the
   repository's `main` branch rules; a workflow alone does not enforce that rule.

For local validation, run `actionlint .github/workflows/ci.yml` from the root,
then the backend and frontend test commands above in their respective directories
with dependencies installed. Action inputs follow the official
[setup-python](https://github.com/actions/setup-python) and
[setup-node](https://github.com/actions/setup-node) documentation.

## Existing execution guidance

The validated plan is `test_cases.md`; do not replace it. `test_report.md` records
the observed outcome of this run. This project already uses pytest 9.1.1 in
`backend/.venv` and Node's built-in test runner in `frontend/`. All required
libraries are in the existing requirements/package manifests; no new dependency
was needed. Reuse the existing interpreter rather than creating another venv.

VS Code settings select `backend/.venv/bin/python`, pytest, and the backend
working directory. The test env example contains only synthetic loopback values.
`tests/conftest.py` replaces inherited application configuration before imports,
ignores the real backend `.env`, disables dotenv in child processes, and rejects
non-loopback socket connections. Configuration tests may load their own temporary
.env files. Normal tests use SQLite and HTTP mock transports; webhook dispatch
is spied on, and worker tests call the real task directly. No production service
or real GitHub action is used.

From the repository root:

```sh
cd backend
.venv/bin/python -m pytest -q -rs --durations=15 --junitxml=../docs/testing/evidence/regression.xml > ../docs/testing/evidence/regression.log 2>&1
cd ../frontend
npm test > ../docs/testing/evidence/frontend.log 2>&1
npm run build > ../docs/testing/evidence/frontend-build.log 2>&1
```

Backend IT-004 writes a synthetic API response to `evidence/inbox-response.json`.
The frontend suite renders those real API rows through `ReviewInbox` using the
application's `pull_request_number` → `pullRequestNumber` mapping. Run backend
before frontend to refresh that cross-component evidence.

## Opt-in performance resources

PT-001/PT-002 load tests skip with a **BLOCKED** reason by default. Skips are never
performance passes. Start Docker Desktop, then use only these dedicated services:

```sh
docker compose -f backend/tests/performance/compose.yaml up -d --wait
cd backend
REVIEWPILOT_PERFORMANCE=1 .venv/bin/python -m pytest tests/performance -q -rs --junitxml=../docs/testing/evidence/performance-attempt.xml > ../docs/testing/evidence/performance-attempt.log 2>&1
cd ..
docker compose -f backend/tests/performance/compose.yaml down
```

The harness accepts no deployment URL: PostgreSQL is fixed to port 55432/database
`reviewpilot_test` with synthetic credentials; Redis is fixed to port 56379.
**It truncates that test database and flushes that Redis instance between runs.**
Reserve those ports for this compose project. PostgreSQL uses tmpfs; Redis has
persistence disabled. It applies migrations only to that database. API port 58000
must also be free. PT-001 pauses workers, then stops/restarts only this compose
project's Redis for the outage subcase. PT-002 launches a real prefork Celery worker
at concurrency 4. API/worker processes are terminated in test finalizers; always
run compose down after the suite, including when a test fails.

HTTP fixtures replace GitHub/OpenAI transport boundaries inside the test worker;
the real retrieval, provider adapter, schema validation, task, ORM and transactions
remain active. Synthetic provider responses wait 0.5 seconds. The API uses one
Uvicorn process with the application engine's default pool configuration recorded
in output. The runner records nearest-rank p50/p95/p99, throughput, process-tree
RSS and `ps` CPU samples, pool acquisition and SQL durations, and sampled PostgreSQL
lock wait counts. Lock sampling can miss short waits; SQL durations include lock
waits but do not isolate them. CPU from `ps` is an averaged diagnostic, not exact
instantaneous utilization. Raw process/resource samples and summaries are saved
under evidence when the workloads execute. Pool acquisition includes pre-ping.
Instrumentation adds overhead, which must be considered when interpreting results.

The proposed thresholds come directly from the validated plan. They are provisional,
not approved product SLOs. A healthy load must finish all three repetitions before
claiming a provisional pass. The current machine could not execute these loads;
that harness still requires runtime validation on the disposable services.

## Stage 3 supplementary browser and peer review

- [Browser report](browser_test_report.md): actual Computer Use results and blockers, kept separate from Stage 2.
- [Browser evidence](evidence/browser/manifest.json): screenshots, observations and SHA-256 digests.
- [Peer demonstration brief](peer_review_brief.md): requirements, historical automated evidence, live demo script and reviewer questions.
- [Peer feedback](peer_feedback.md): pending genuine team feedback; Phase F has not begun.

Do not start Docker for this assignment. The opt-in performance instructions above
are historical reproducibility guidance; full workloads remain BLOCKED. Do not
substitute deployed-browser checks for full performance tests or fabricate team feedback.
