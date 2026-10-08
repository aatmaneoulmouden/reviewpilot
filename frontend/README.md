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

In deployment, route `/api` to FastAPI through the same-origin web server (or
configure an equivalent reverse proxy); frontend API requests are same-origin
and do not expose backend credentials.
