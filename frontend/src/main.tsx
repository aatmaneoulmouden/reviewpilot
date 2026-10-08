import React from 'react'
import ReactDOM from 'react-dom/client'
import { ClerkProvider } from '@clerk/react'
import { ShieldCheck } from 'lucide-react'
import { BrowserRouter } from 'react-router-dom'
import App from './App'
import './styles.css'

const publishableKey = import.meta.env.VITE_CLERK_PUBLISHABLE_KEY

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    {publishableKey ? (
      <ClerkProvider
        publishableKey={publishableKey}
        signInUrl="/sign-in"
        signUpUrl="/sign-up"
        signInFallbackRedirectUrl="/"
        signUpFallbackRedirectUrl="/"
      >
        <BrowserRouter>
          <App />
        </BrowserRouter>
      </ClerkProvider>
    ) : (
      <main className="setup-needed">
        <span className="brand-mark"><ShieldCheck size={19} /></span>
        <p className="form-kicker">CLERK SETUP REQUIRED</p>
        <h1>Connect your sign-in.</h1>
        <p>For local development, set <code>VITE_CLERK_PUBLISHABLE_KEY</code> in <code>frontend/.env.local</code>, then restart the dev server. For production, set <code>VITE_CLERK_PUBLISHABLE_KEY</code> in your Vercel project's environment variables, then redeploy.</p>
      </main>
    )}
  </React.StrictMode>,
)
