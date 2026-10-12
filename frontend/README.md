# ReviewPilot frontend

React, TypeScript, Vite, and Clerk-hosted authentication UI. Clerk manages the
user session; authenticated GitHub connection and repository data are loaded
from the FastAPI backend.

## Run locally

1. Create a Clerk application in the [Clerk Dashboard](https://dashboard.clerk.com/).
2. Copy `.env.example` to `.env.local` and set `VITE_CLERK_PUBLISHABLE_KEY` to
   the application's publishable key. `VITE_API_PROXY_TARGET` defaults to
   `http://localhost:8000` for the backend.
3. In Clerk's allowed redirect URLs, add `http://localhost:5173` for local
   development.
4. Run `npm install` and `npm run dev` from this directory.

Sign-in and sign-up are available at `/sign-in` and `/sign-up`. The root route
redirects signed-out visitors to sign-in and shows the account workspace to
authenticated users. Clerk's dashboard controls enabled sign-in methods,
verification, and account policies.

Configure the backend's `AUTH_AUTHORIZED_PARTIES` to include the frontend
origin, and set `AUTH_ISSUER` and `CLERK_SECRET_KEY` for the same Clerk
instance. Start FastAPI on the proxy target above. The frontend sends Clerk
session JWTs as Bearer tokens to `/api/github`.

## GitHub App callbacks

Set the GitHub App's **Setup URL** and **User authorization callback URL** to
`http://localhost:5173/github/callback` in local development. Set the backend's
`GITHUB_CALLBACK_URL` to that exact URL as well. The frontend retains the
installation ID and short-lived state in tab session storage while GitHub
redirects through installation setup and user authorization. The backend
validates the state, verifies installation ownership, and returns the live
connection and repository list.

For this two-step flow, **disable Request user authorization (OAuth) during
installation**, and **enable Redirect on update** so an existing installation's
repository changes return to setup too. The setup redirect supplies
`installation_id`, `setup_action`, and the state from the installation URL;
the frontend then redirects to OAuth and submits the resulting code with
the retained installation ID and state. Keep the same browser tab and use
`localhost:5173` throughout; state expires after ten minutes.

Alternatively, OAuth during installation may be enabled with the same user
authorization callback URL; GitHub then disables the Setup URL. The frontend
also accepts a callback containing both `code` and `installation_id`. Do not
point either redirect at the backend: its callback is an authenticated JSON
POST endpoint, not a browser GET endpoint.

## Production deployment on Cloudflare Pages

The current Pages project is `reviewpilot`, served at
`https://reviewpilot-16n.pages.dev`. In **Workers & Pages → reviewpilot →
Settings → Build**, use root directory `frontend`, build command `npm run build`,
and output directory `dist`. These settings are already configured in the
current project. Keep `VITE_CLERK_PUBLISHABLE_KEY` configured for the intended
Clerk instance; public Vite variables are embedded at build time.

Pages does not apply `vercel.json`. Without an API Function, `/api/*` falls
through to the SPA and returns `index.html` with HTTP 200. The shared API client
then fails to parse that HTML as JSON.

`functions/api/[[path]].js` provides the Pages equivalent of the Vercel API
rewrite: it forwards `/api/*` to `https://reviewpilot-u1oa.onrender.com`, retaining
the path, query string, HTTP method, body, and Clerk Authorization header.
Browser cookies are not forwarded. API responses are not cached. Backend JSON
errors retain their status; upstream HTML, redirects, and network failures
produce a sanitized JSON 502. Requests remain same-origin, so no backend CORS
change or `VITE_API_BASE_URL` is required. `VITE_API_PROXY_TARGET` remains a
local-development setting only.

The `functions` directory must stay under the Pages project root (`frontend`),
alongside `package.json`, rather than inside `dist`. Vite copies
`public/_routes.json` into `dist` to invoke Functions only for `/api/*`, leaving
assets and client routes on static Pages routing. See
[Pages Functions setup](https://developers.cloudflare.com/pages/functions/get-started/)
and [Pages Functions routing](https://developers.cloudflare.com/pages/functions/routing/).

Deploy these source changes through the existing Git integration after approval.
A fresh Pages build/deployment is required to include the Function and updated
client error message. Retrying an old commit will not include the fix. Dashboard
drag-and-drop uploads do not deploy Functions; use Git integration or Wrangler.
See [Cloudflare's known issues](https://developers.cloudflare.com/pages/platform/known-issues/).

No production environment edits are needed for the routing fix. In Render,
verify `AUTH_AUTHORIZED_PARTIES` includes `https://reviewpilot-16n.pages.dev`
and `GITHUB_CALLBACK_URL` is `https://reviewpilot-16n.pages.dev/github/callback`;
the GitHub App setup and authorization callbacks must match that frontend URL.
Change these only with approval if they are currently incorrect. Keep all
secret credentials on Render, never in frontend `VITE_*` variables.

After deployment, verify both `GET /api/github/connection` and `GET /api/reviews`
return JSON. Signed-out requests should return the backend's JSON 401;
signed-in requests should return the appropriate user data. Check sign-in,
GitHub callbacks, and monitored repository saving in the same browser tab.
Render's free service can take 50 seconds or more to wake after inactivity;
allow it to wake before interpreting a temporary 502 as a persistent failure.

## Production deployment on Vercel

Import this repository into Vercel and use these project settings:

| Setting | Value |
| --- | --- |
| Framework Preset | Vite |
| Root Directory | `frontend` |
| Install Command | `npm ci` |
| Build Command | `npm run build` |
| Output Directory | `dist` |
| Required environment variable | `VITE_CLERK_PUBLISHABLE_KEY` |

Set `VITE_CLERK_PUBLISHABLE_KEY` for the Production environment to the
publishable key from your production Clerk instance before building. Vite
embeds this public key at build time; changing it requires a redeployment.
If using Preview deployments, configure their Clerk environment separately.
Never put Clerk secret keys, GitHub client secrets, or private keys in Vercel's
frontend variables or any `VITE_*` variable.

`vercel.json` forwards `/api/:path*` to
`https://reviewpilot-u1oa.onrender.com/api/:path*`, retaining the `/api` prefix.
For example, `/api/github/connection` reaches Render at
`/api/github/connection`. The API rewrite comes first, followed by the SPA
fallback to `/index.html` for client routes such as `/sign-in`, `/sign-up`,
and `/github/callback`. Existing frontend API requests stay same-origin;
the browser calls the frontend origin and Vercel proxies requests to Render.
See [Vercel rewrites](https://vercel.com/docs/routing/rewrites) and
[Vite SPA routing](https://vercel.com/docs/frameworks/frontend/vite).

`VITE_API_PROXY_TARGET` configures **only the local development proxy** in
`vite.config.ts`. Setting it in Vercel does not change production routing;
the production backend destination is configured in `vercel.json`.

### Clerk and Render

Choose one canonical HTTPS frontend origin (scheme and hostname, with no path
or trailing slash). For production Clerk, use a custom domain you control,
attach it to Vercel, and configure that domain in Clerk's production instance.
Complete Clerk's DNS verification and any required production sign-in provider
credentials; development instance settings are not all copied to production.
Configure the canonical origin in Clerk's allowed redirect URLs as needed,
with sign-in and sign-up at `/sign-in` and `/sign-up` and return to `/`.
Follow [Clerk's production checklist](https://clerk.com/docs/guides/development/deployment/production).
Production Clerk keys do not work with the host's generated preview domains;
use a separately configured environment/domain for previews. See
[Clerk environments](https://clerk.com/docs/guides/development/managing-environments).

In the Render backend service, configure these settings for the **same
production Clerk instance** as the frontend:

| Render setting | Configuration |
| --- | --- |
| `AUTH_PROVIDER` | `clerk` |
| `AUTH_ISSUER` | Exact production Clerk session JWT `iss`, including its scheme and any trailing slash. Do not substitute the frontend origin. |
| `AUTH_AUTHORIZED_PARTIES` | Canonical frontend origin; use a comma-separated list only for other explicitly trusted frontend origins. No paths or trailing slashes. |
| `CLERK_SECRET_KEY` | Production Clerk secret key, stored only in Render's backend environment. Required for the existing default-session user lookup. |

Restart/redeploy the Render service after changing its environment. Keep the
existing backend GitHub App credentials configured there. See the
[backend authentication settings](../backend/README.md#managed-authentication) for
details. A Vercel rewrite does not replace backend Bearer-token validation.

### Production GitHub App callbacks

Set all three callback settings to the **exact same URL**: the canonical
frontend origin followed by `/github/callback`:

- GitHub App **Setup URL**.
- GitHub App **User authorization callback URL**.
- Render backend **`GITHUB_CALLBACK_URL`**.

For the existing two-step installation flow, **disable Request user
authorization (OAuth) during installation** and **enable Redirect on update**.
GitHub first returns the installation ID and state to the Setup URL, then the
frontend redirects to user authorization and submits the resulting code to
the backend. Keep the entire flow in the **same browser tab** and return to
the **same frontend origin** where it started: the pending state and
installation ID live in tab session storage. Do not switch between a custom
domain, a `vercel.app` alias, or a preview URL midway. Complete the flow within
ten minutes; start a new connection if state expires.

Do not point browser callbacks to Render's `/api/github/callback`: that route
expects an authenticated JSON POST. `/github/callback` is the frontend browser
route that performs the POST through Vercel's API rewrite.

### Deployed smoke tests

After configuring the services and deploying, test on the canonical origin:

1. Open `/`, `/sign-in`, and `/sign-up` directly and refresh them. Confirm the
   SPA loads, assets resolve, and Clerk sign-in/sign-up and sign-out work.
2. Open `/github/callback` directly without starting authorization. Confirm the
   SPA shows its missing-state error instead of a Vercel 404.
3. Request `/api/github/connection` while signed out. Expect the backend's
   authentication error (401), not `index.html`. After sign-in, inspect browser
   network requests: `/api/github/connection` and `/api/github/repositories`
   should return backend JSON from the frontend origin with a Bearer token.
   An account without a GitHub connection should show the disconnected state.
4. Connect a GitHub App installation in the same tab. Confirm setup, OAuth,
   return to `/github/callback`, and the authenticated
   `POST /api/github/callback` complete, then the workspace lists accessible
   repositories. Also verify reconnecting/updating an existing installation
   returns through setup with **Redirect on update** enabled.
5. Confirm API failures remain backend responses rather than SPA HTML and
   that no missing-key setup screen appears. Do not copy tokens, callback
   codes, or credentials into logs or screenshots when recording results.

### Vercel Hobby eligibility

Hobby is limited to personal, non-commercial use. Commercial ReviewPilot
deployments require a suitable paid plan; see
[Vercel fair use](https://vercel.com/docs/limits/fair-use-guidelines).
Hobby cannot deploy private repositories owned by GitHub organizations,
GitLab groups, or Bitbucket workspaces. Git-triggered deployments also require
the commit author to match the Hobby team owner via their linked Git account.
Confirm repository ownership and author eligibility before importing; see
[Vercel Git eligibility](https://vercel.com/docs/git#using-hobby-teams).

### Monitored repository selection

The workspace lists accessible repositories with `GET /api/github/repositories`
and loads the saved selection with `GET /api/repositories/monitored`. Check the
repositories to monitor and choose **Save monitored repositories** to replace
the selection with `PUT /api/repositories/monitored`, sending
`{"repository_ids": [<GitHub repository ID>, ...]}`. Selections are retained
while loading additional pages. Deselect all repositories and save to stop monitoring every repository. All three requests use the Clerk session Bearer token.

GitHub webhooks are delivered directly by GitHub to the backend. The frontend
does not call the GitHub webhook endpoint.

### Review inbox

`ReviewInbox` accepts typed review rows with the backend status values
`Queued`, `Running`, `Completed`, and `Failed`, and displays a distinct badge
for each. The workspace loads `GET /api/reviews` with the Clerk Bearer token and refreshes
every 15 seconds. The backend returns the latest 100 reviews for the current
user’s active monitored repositories. Loading, retry, empty, and error states
are shown in the inbox.
