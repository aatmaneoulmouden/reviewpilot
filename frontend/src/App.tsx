import { SignIn, SignUp, UserButton, useAuth, useUser } from '@clerk/react'
import { ArrowUpRight, Check, GitPullRequest, ShieldCheck, Sparkles } from 'lucide-react'
import { Navigate, Route, Routes } from 'react-router-dom'

function AuthLayout({ mode }: { mode: 'sign-in' | 'sign-up' }) {
  const isSignIn = mode === 'sign-in'

  return (
    <main className="auth-layout">
      <aside className="brand-panel">
        <a className="wordmark" href="/" aria-label="ReviewPilot home">
          <span className="brand-mark"><GitPullRequest size={19} strokeWidth={2.2} /></span>
          <span>reviewpilot<span className="wordmark-period">.</span></span>
        </a>

        <div className="brand-copy">
          <p className="eyebrow"><span className="eyebrow-dot" /> YOUR CODE, IN GOOD HANDS</p>
          <h1>Ship with<br />a second set<br /><span>of eyes.</span></h1>
          <p className="brand-description">Thoughtful reviews for the work that moves your team forward.</p>
        </div>

        <div className="review-note">
          <div className="review-note-icon"><Sparkles size={16} /></div>
          <div>
            <p className="review-note-title">A clearer review cycle</p>
            <p className="review-note-copy">Less back-and-forth. More confidence in every merge.</p>
          </div>
          <ArrowUpRight className="review-note-arrow" size={17} />
        </div>
        <span className="panel-index">01 <span /> REVIEW WITH CLARITY</span>
      </aside>

      <section className="auth-panel">
        <div className="auth-topline">
          <span className="secure-label"><ShieldCheck size={15} /> SECURE WORKSPACE</span>
          <span className="auth-switch">
            {isSignIn ? 'New to ReviewPilot?' : 'Already have an account?'}{' '}
            <a href={isSignIn ? '/sign-up' : '/sign-in'}>{isSignIn ? 'Create account' : 'Sign in'}</a>
          </span>
        </div>

        <div className="auth-content">
          <span className="mobile-wordmark"><span className="brand-mark"><GitPullRequest size={18} /></span> reviewpilot<span className="wordmark-period">.</span></span>
          <p className="form-kicker">{isSignIn ? 'WELCOME BACK' : 'GET STARTED'}</p>
          <h2>{isSignIn ? 'Good to see you.' : 'Make room for better reviews.'}</h2>
          <p className="form-description">
            {isSignIn ? 'Sign in to pick up where your team left off.' : 'Create your account and bring clarity to your code reviews.'}
          </p>
          <div className="clerk-widget">
            {isSignIn ? (
              <SignIn routing="path" path="/sign-in" signUpUrl="/sign-up" />
            ) : (
              <SignUp routing="path" path="/sign-up" signInUrl="/sign-in" />
            )}
          </div>
          <p className="privacy-note"><ShieldCheck size={14} /> Your account is protected with Clerk authentication.</p>
        </div>

        <footer className="auth-footer"><span>REVIEWPILOT</span><span>BUILT FOR BETTER SOFTWARE</span></footer>
      </section>
    </main>
  )
}

function Workspace() {
  const { user } = useUser()
  const firstName = user?.firstName || 'there'

  return (
    <main className="workspace-page">
      <header className="workspace-header">
        <a className="wordmark workspace-wordmark" href="/" aria-label="ReviewPilot home">
          <span className="brand-mark"><GitPullRequest size={19} strokeWidth={2.2} /></span>
          <span>reviewpilot<span className="wordmark-period">.</span></span>
        </a>
        <div className="workspace-user"><span>{user?.primaryEmailAddress?.emailAddress}</span><UserButton /></div>
      </header>
      <section className="workspace-content">
        <p className="form-kicker">YOUR WORKSPACE</p>
        <h1>Welcome, {firstName}.</h1>
        <p className="workspace-description">You’re signed in and ready to review with clarity.</p>
        <div className="session-status"><span className="status-icon"><Check size={17} /></span><div><strong>Account connected</strong><span>Your ReviewPilot session is active.</span></div><ShieldCheck className="status-shield" size={20} /></div>
      </section>
      <footer className="workspace-footer"><span>REVIEWPILOT</span><span>BUILT FOR BETTER SOFTWARE</span></footer>
    </main>
  )
}

function ProtectedWorkspace() {
  const { isLoaded, isSignedIn } = useAuth()

  if (!isLoaded) return <div className="auth-loading" role="status">Loading your workspace...</div>
  return isSignedIn ? <Workspace /> : <Navigate to="/sign-in" replace />
}

export default function App() {
  return (
    <Routes>
      <Route path="/sign-in/*" element={<AuthLayout mode="sign-in" />} />
      <Route path="/sign-up/*" element={<AuthLayout mode="sign-up" />} />
      <Route path="/" element={<ProtectedWorkspace />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}