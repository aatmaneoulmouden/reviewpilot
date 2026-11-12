# BUG-001 · Cloudflare Pages preview stalled after REQ-005

**Classification E · Root cause unresolved.** Cloudflare reported the build complete and the preview remained active in the deploy stage. A deployment-specific publishing or finalization problem is the leading hypothesis. Cloudflare published the identical Git tree to production during the same window. The affected job exposed no stage-level error that would establish a platform fault, a preview configuration problem, or the exact point at which publishing stopped.

## Incident and timeline

Cloudflare Pages project `reviewpilot` is linked to `aatmaneoulmouden/reviewpilot`. The affected preview is deployment `2f9d9265-3d0c-46c2-a169-608335f9f992`, branch `feat/req-005-finding-report`, commit `6cbe180c98d99d3a9ffc28a3dfb459f098830d94`.

| Deployment on November 12, 2026 (CST) | Commit and branch | Observed result |
| --- | --- | --- |
| Previous successful preview, 10:24 a.m. | `e3cf94baa81e3f1a07b10e1eee8a58016fef4cca`, `feat/manual-review-retry` | 38s total, 27s build, 6s deploy. Worker compiled and assets published. |
| Affected preview, observed shortly after noon | `6cbe180c98d99d3a9ffc28a3dfb459f098830d94`, `feat/req-005-finding-report` | Initialize 4s, clone 2s, build 1m 23s. Deploy was still active at 29m 48s on the last dashboard check. |
| Latest successful deployment overall, 11:55 a.m. | `e49d62fd27db3f5ea4b2609cf496edfdc0fa7d99`, `main` | 50s total, 38s build, 7s deploy. Worker compiled, assets published, and the URL opened ReviewPilot. |

The preceding production deployment on `main` was `bb9bfe4a992b2a5f74a345784337611abdeeb63b`, the direct parent of the affected commit. The project history showed the affected preview as the only loading entry among the latest deployments inspected.

[Cloudflare project history](https://dash.cloudflare.com/6b587371f67265fd2e35c2b4d1634913/pages/view/reviewpilot) · [Affected preview](https://dash.cloudflare.com/6b587371f67265fd2e35c2b4d1634913/pages/view/reviewpilot/2f9d9265-3d0c-46c2-a169-608335f9f992) · [Previous successful preview](https://dash.cloudflare.com/6b587371f67265fd2e35c2b4d1634913/pages/view/reviewpilot/92c21139-0118-460a-9d9d-f8f9d76f3b12) · [Successful REQ-005 production deployment](https://dash.cloudflare.com/6b587371f67265fd2e35c2b4d1634913/pages/view/reviewpilot/e086e639-b599-45fa-bc4f-4dc81cf56dad)

## Build and publishing evidence

- **Affected preview.** The dashboard showed “Getting things ready…” and the downloaded log was 0 bytes. The Assets uploaded link returned to Build log, so upload completion could not be verified. The Functions view was available and showed routing metadata, which did not establish that the Function published. The deployment URL displayed “Deployment Not Found.” The final outcome, affected build's Node/npm versions, upload progress, Function publish result, and any internal error or limit remain unknown. [Affected preview URL](https://2f9d9265.reviewpilot-16n.pages.dev/)
- **Previous successful preview.** The downloaded log recorded Node `22.23.4`, npm `10.9.9`, Vite `5.4.21`, and Wrangler `3.114.17`. Wrangler found `/functions` and `_routes.json`, compiled the Worker, uploaded two assets with one already present, and reported “Assets published!” and “Your site was deployed!” Cloudflare reported 295.90 kB of JS and 25.14 kB of CSS.
- **Successful REQ-005 production deployment.** The downloaded log recorded the same tool versions, successful Worker compilation, upload completion with all three assets already present, and explicit publish and deploy success. The asset names and reported sizes matched the current local build. The shared assets being present does not identify which job uploaded them or prove that the preview finished. The deployment URL loaded ReviewPilot in Chrome. [Production deployment URL](https://e086e639.reviewpilot-16n.pages.dev/)
- **Official service status.** No active Pages publishing incident was listed during the check. Cloudflare's active Workers Event Subscription incident described missing subscription events and stated that changes to Workers were working normally. No evidence tied that incident to this preview. [Cloudflare System Status](https://www.cloudflarestatus.com/) · [Workers Event Subscription incident](https://www.cloudflarestatus.com/incidents/0ocqieaifg7h)

## REQ-005 and configuration comparison

The affected commit and successful production merge resolve to the identical Git tree `12054f3f56275a94b41afe644ba9ab2424a2bf14`. Compared with the successful `e3cf94b` preview, the only frontend changes are `src/ReviewInbox.tsx`, `src/styles.css`, and `tests/review-inbox.test.mjs`. The review UI consumes additional API fields and renders category, model confidence, evidence, impact, advisory text, review scope, historical fallbacks, and commit-pinned GitHub links. The backend sorts findings by severity and the UI preserves the API order. The lockfile, dependencies, TypeScript and Vite settings, Pages Function, routing manifest, and environment variable requirements are unchanged. No reproducible code-related publishing failure was found.

- **Monorepo settings.** Project settings show `frontend`, `npm run build`, `dist`, and build system Version 3. The three deployment snapshots render the directories as `/frontend` and `/dist`. Both successful jobs resolved the frontend, generated `dist`, and found the sibling Functions directory using those settings. The displayed leading slashes require no correction. The project uses the explicit build command. The dashboard did not expose a separate framework preset in the settings inspected. Production tracks `main` and previews cover all non-production branches.
- **Environment.** The affected snapshot, prior preview, and successful production snapshot each list `VITE_CLERK_PUBLISHABLE_KEY`. It is embedded by Vite and read when the browser starts the app. API calls use same-origin `/api/*`, forwarded by `frontend/functions/api/[[path]].js` to Render. A frontend API base URL is unnecessary and `VITE_API_PROXY_TARGET` only controls the local Vite development proxy. Preview sign-in, allowed origins, and live API calls still require a published preview to verify.
- **Functions and limits.** Vite copies `public/_routes.json` into `dist`, which routes only `/api/*` to the Pages Function. Cloudflare builds that Function separately from the sibling `functions` directory. There is no tracked Wrangler configuration, no generated Worker in `dist`, and no reported deployment limit in the available evidence. The successful logs both record the same Function compilation path.

[Pages project build and preview settings](https://dash.cloudflare.com/6b587371f67265fd2e35c2b4d1634913/pages/view/reviewpilot/settings/preview) · [Repository deployment documentation](../../frontend/README.md#production-deployment-on-cloudflare-pages)

## Local verification

The working tree was clean at inspection and no applicable `AGENTS.md` was found. Checks ran from `frontend` with Node `24.19.0` and npm `11.17.0`.

| Check | Result |
| --- | --- |
| `npm ci --no-audit --no-fund` | Passed. npm warned about install-script approval coverage for esbuild and fsevents. |
| `npm run build` | Passed. `tsc -b` and Vite production build completed. Vite transformed 1,654 modules without build warnings. |
| `npm test` | 37 passed, 0 failed, 0 skipped. Coverage includes REQ-005 report rendering and historical reports, REQ-004A retry, Clerk token handling, and Pages API proxy behavior. |
| Baseline build of `e3cf94b` | Passed from a temporary Git export. Its unconfigured Clerk environment changed the local JS bundle, so the hosted baseline log supplies the comparable asset sizes above. |
| Standalone lint and typecheck | No lint or standalone typecheck script is defined. The build ran TypeScript checking. |
| Affected URL and authenticated smoke tests | Chrome reached Cloudflare's “Deployment Not Found” response. Authenticated preview checks were blocked. Terminal URL probes separately failed DNS resolution. |

The local output contained `index.html` (526 B), `_routes.json` (61 B), `assets/index-DFio0kWw.css` (25,300 B), and `assets/index-Dog8N-mb.js` (296,951 B). The HTML referenced both assets with root-relative `/assets/` URLs. There were no source maps or additional generated deployment files.

## Resolution and follow-up

No application or hosted configuration change was justified. Recheck the original deployment and its URL. If it remains stuck or ends unsuccessfully, manually retry the same preview commit once with the existing settings. Capture the new deployment ID, stage timings, and log. Verify that the new URL opens ReviewPilot, the Function serves the expected API responses, and Clerk sign-in, finding reports, and manual retry work from that preview origin.

If a second job stalls with the same symptoms, send Cloudflare support both deployment IDs, the successful production deployment ID, the UTC time window, and the empty-log symptom. Ask for internal stage diagnostics covering asset upload, Function publishing, and deployment finalization. The original preview's eventual outcome and any preview-specific runtime configuration remain open.
