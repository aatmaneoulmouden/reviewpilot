# ReviewPilot frontend

React, TypeScript, Vite, and Clerk-hosted authentication UI. Authentication
sessions and identity are managed by Clerk; this frontend does not implement
backend authentication or call the API.

## Run locally

1. Create a Clerk application in the [Clerk Dashboard](https://dashboard.clerk.com/).
2. Copy `.env.example` to `.env.local` and set `VITE_CLERK_PUBLISHABLE_KEY` to
   the application's publishable key.
3. In Clerk's allowed redirect URLs, add `http://localhost:5173` for local
   development.
4. Run `npm install` and `npm run dev` from this directory.

Sign-in and sign-up are available at `/sign-in` and `/sign-up`. The root route
redirects signed-out visitors to sign-in and shows the account workspace to
authenticated users. Clerk's dashboard controls enabled sign-in methods,
verification, and account policies.