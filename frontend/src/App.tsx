import { SignIn, SignUp, UserButton, useAuth, useUser } from '@clerk/react'
import {
  ArrowUpRight,
  Check,
  CheckCircle2,
  GitBranch,
  GitPullRequest,
  Github,
  ShieldCheck,
  Sparkles,
} from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'

type ConnectionHealth = 'not_connected' | 'healthy' | 'disconnected' | 'suspended' | 'unavailable' | 'forbidden' | 'invalid_credentials'

type GitHubConnection = {
  github_login: string
  installation_account_login: string | null
  installation_account_type: string | null
  status: string
}

type ConnectionResponse = {
  connected: boolean
  health: ConnectionHealth
  connection: GitHubConnection | null
}

type Repository = {
  id: number
  name: string
  full_name: string
  owner_login: string
  private: boolean
  html_url: string
  default_branch: string | null
  description: string | null
  language: string | null
  archived: boolean
  disabled: boolean
}

type RepositoriesResponse = {
  repositories: Repository[]
  total_count: number
  page: number
  per_page: number
  has_more: boolean
}

async function githubRequest<T>(getToken: () => Promise<string | null>, path: string, init: RequestInit = {}): Promise<T> {
  const token = await getToken()
  if (!token) throw new Error('Your ReviewPilot session has expired. Sign in again to continue.')

  const headers = new Headers(init.headers)
  headers.set('Authorization', `Bearer ${token}`)
  if (init.body) headers.set('Content-Type', 'application/json')

  const response = await fetch(`/api/github${path}`, { ...init, headers })
  if (!response.ok) {
    const payload = await response.json().catch(() => null) as { detail?: string } | null
    throw new Error(payload?.detail || `GitHub request failed (${response.status}).`)
  }
  return response.json() as Promise<T>
}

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
  const { getToken } = useAuth()
  const firstName = user?.firstName || 'there'
  const [connection, setConnection] = useState<ConnectionResponse | null>(null)
  const [repositories, setRepositories] = useState<Repository[]>([])
  const [totalRepositories, setTotalRepositories] = useState(0)
  const [repoPage, setRepoPage] = useState(1)
  const [hasMoreRepositories, setHasMoreRepositories] = useState(false)
  const [loading, setLoading] = useState(true)
  const [action, setAction] = useState<'connect' | 'disconnect' | 'repositories' | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true

    async function loadWorkspace() {
      setLoading(true)
      setError('')
      try {
        const current = await githubRequest<ConnectionResponse>(getToken, '/connection')
        if (!active) return
        setConnection(current)
        if (current.connected && current.health === 'healthy') {
          const result = await githubRequest<RepositoriesResponse>(getToken, '/repositories?page=1&per_page=30')
          if (!active) return
          setRepositories(result.repositories)
          setTotalRepositories(result.total_count)
          setRepoPage(result.page)
          setHasMoreRepositories(result.has_more)
        } else {
          setRepositories([])
          setTotalRepositories(0)
          setHasMoreRepositories(false)
        }
      } catch (loadError) {
        if (active) setError(loadError instanceof Error ? loadError.message : 'Could not load GitHub data.')
      } finally {
        if (active) setLoading(false)
      }
    }

    void loadWorkspace()
    return () => { active = false }
  }, [getToken])

  async function connectGitHub() {
    setAction('connect')
    setError('')
    try {
      const result = await githubRequest<{ authorization_url: string; installation_url: string }>(getToken, '/authorization', { method: 'POST' })
      const authorizationUrl = new URL(result.authorization_url)
      const installationUrl = new URL(result.installation_url)
      const state = authorizationUrl.searchParams.get('state')
      if (authorizationUrl.origin !== 'https://github.com' || installationUrl.origin !== 'https://github.com'
        || !state || installationUrl.searchParams.get('state') !== state) {
        throw new Error('The backend returned invalid GitHub authorization links.')
      }
      sessionStorage.setItem('reviewpilot.github.authorizationUrl', authorizationUrl.href)
      sessionStorage.setItem('reviewpilot.github.state', state)
      sessionStorage.removeItem('reviewpilot.github.installationId')
      sessionStorage.removeItem('reviewpilot.github.setupAction')
      window.location.assign(installationUrl.href)
    } catch (connectError) {
      setError(connectError instanceof Error ? connectError.message : 'Could not start GitHub authorization.')
      setAction(null)
    }
  }

  async function disconnectGitHub() {
    setAction('disconnect')
    setError('')
    try {
      const result = await githubRequest<ConnectionResponse>(getToken, '/connection', { method: 'DELETE' })
      setConnection(result)
      setRepositories([])
      setTotalRepositories(0)
      setHasMoreRepositories(false)
    } catch (disconnectError) {
      setError(disconnectError instanceof Error ? disconnectError.message : 'Could not disconnect GitHub.')
    } finally {
      setAction(null)
    }
  }

  async function loadMoreRepositories() {
    setAction('repositories')
    setError('')
    try {
      const result = await githubRequest<RepositoriesResponse>(
        getToken, `/repositories?page=${repoPage + 1}&per_page=30`,
      )
      setRepositories((current) => [...current, ...result.repositories])
      setTotalRepositories(result.total_count)
      setRepoPage(result.page)
      setHasMoreRepositories(result.has_more)
    } catch (repositoryError) {
      setError(repositoryError instanceof Error ? repositoryError.message : 'Could not load more repositories.')
    } finally {
      setAction(null)
    }
  }

  const healthLabels: Record<ConnectionHealth, string> = {
    not_connected: 'Not connected',
    healthy: 'Connected',
    disconnected: 'Disconnected',
    suspended: 'Installation suspended',
    unavailable: 'GitHub unavailable',
    forbidden: 'Permission needed',
    invalid_credentials: 'Credentials need attention',
  }
  const githubConnected = connection?.connected ?? false
  const health = connection?.health ?? 'not_connected'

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

        <div className="connection-card">
          <div className="connection-header">
            <div>
              <p className="form-kicker">GITHUB CONNECTION</p>
              <h2>Connect your repositories</h2>
            </div>
            <span className={`status-pill ${health === 'healthy' ? 'connected' : 'pending'}`}>
              {connection ? healthLabels[health] : 'Checking'}
            </span>
          </div>

          <div className="connection-body">
            <div className="github-summary">
              <div className="github-icon"><Github size={24} /></div>
              <div>
                <strong>
                  {githubConnected
                    ? `Connected as ${connection?.connection?.github_login ?? 'GitHub user'}`
                    : 'GitHub account not linked'}
                </strong>
                <p>
                  {githubConnected
                    ? connection?.connection?.installation_account_login
                      ? `App installed for ${connection.connection.installation_account_login}${connection.connection.installation_account_type ? ` (${connection.connection.installation_account_type})` : ''}.`
                      : 'Your GitHub App installation is connected.'
                    : 'Connect a GitHub App installation to browse its accessible repositories.'}
                </p>
              </div>
            </div>

            <div className="connection-actions">
              <button
                type="button"
                className="primary-btn"
                onClick={githubConnected ? disconnectGitHub : connectGitHub}
                disabled={loading || action !== null}
              >
                {action === 'connect' ? 'Opening GitHub...' : action === 'disconnect' ? 'Disconnecting...' : githubConnected ? 'Disconnect GitHub' : 'Connect GitHub'}
              </button>
            </div>

            {error && <p className="api-message" role="alert">{error}</p>}

            <div className="connection-steps" aria-label="GitHub setup steps">
              <div className="step-item">
                <span className={`step-indicator ${githubConnected ? 'done' : ''}`}>
                  {githubConnected ? <CheckCircle2 size={16} /> : <span>1</span>}
                </span>
                <div>
                  <strong>Install and authorize</strong>
                  <p>Install the ReviewPilot GitHub App, then authorize your GitHub identity.</p>
                </div>
              </div>
              <div className="step-item">
                <span className={`step-indicator ${githubConnected ? 'done' : ''}`}>{githubConnected ? <CheckCircle2 size={16} /> : <span>2</span>}</span>
                <div>
                  <strong>Browse accessible repositories</strong>
                  <p>Review the repositories granted to the GitHub App installation.</p>
                </div>
              </div>
              <div className="step-item">
                <span className="step-indicator">3</span>
                <div>
                  <strong>Manage the connection</strong>
                  <p>Connection health and repository access are refreshed from GitHub.</p>
                </div>
              </div>
            </div>

            {loading && <p className="repository-empty" role="status">Loading GitHub connection...</p>}
            {!loading && githubConnected && health === 'healthy' && (
              <section className="repositories-section" aria-label="Accessible repositories">
                <div className="repositories-heading">
                  <h3>Accessible repositories</h3>
                  <span>{repositories.length} of {totalRepositories}</span>
                </div>
                {repositories.length === 0 ? (
                  <p className="repository-empty">No repositories are currently available to this installation.</p>
                ) : (
                  <div className="repo-list">
                    {repositories.map((repo) => (
                      <a key={repo.id} className="repo-row" href={repo.html_url} target="_blank" rel="noreferrer">
                        <div className="repo-meta">
                          <span className="repo-icon"><GitBranch size={16} /></span>
                          <div>
                            <strong>{repo.full_name}</strong>
                            <span>{repo.description || [repo.language, repo.default_branch ? `Default: ${repo.default_branch}` : null].filter(Boolean).join(' · ') || 'Repository'}</span>
                          </div>
                        </div>
                        <span className={`badge ${repo.archived || repo.disabled ? 'muted' : 'active'}`}>
                          {repo.archived ? 'Archived' : repo.disabled ? 'Disabled' : repo.private ? 'Private' : 'Public'}
                        </span>
                      </a>
                    ))}
                  </div>
                )}
                {hasMoreRepositories && (
                  <button type="button" className="secondary-btn load-more-btn" onClick={loadMoreRepositories} disabled={action !== null}>
                    {action === 'repositories' ? 'Loading...' : 'Load more repositories'}
                  </button>
                )}
              </section>
            )}
          </div>
        </div>
      </section>
      <footer className="workspace-footer"><span>REVIEWPILOT</span><span>BUILT FOR BETTER SOFTWARE</span></footer>
    </main>
  )
}

function GitHubCallback() {
  const { getToken, isLoaded } = useAuth()
  const started = useRef(false)
  const [message, setMessage] = useState('Verifying the GitHub installation...')
  const [error, setError] = useState('')

  useEffect(() => {
    if (!isLoaded || started.current) return
    started.current = true

    async function finishAuthorization() {
      const params = new URLSearchParams(window.location.search)
      const state = params.get('state')
      const pendingState = sessionStorage.getItem('reviewpilot.github.state')
      const authorizationUrlValue = sessionStorage.getItem('reviewpilot.github.authorizationUrl')
      const clearPending = () => {
        sessionStorage.removeItem('reviewpilot.github.authorizationUrl')
        sessionStorage.removeItem('reviewpilot.github.state')
        sessionStorage.removeItem('reviewpilot.github.installationId')
        sessionStorage.removeItem('reviewpilot.github.setupAction')
      }
      const showError = (text: string) => {
        window.history.replaceState(null, '', '/github/callback')
        clearPending()
        setError(text)
      }

      if (params.has('error')) {
        showError('GitHub authorization was cancelled or could not be completed. Start again from your workspace.')
        return
      }
      if (!state || !pendingState || state !== pendingState) {
        showError('The GitHub authorization state is missing or expired. Start a new connection from your workspace.')
        return
      }

      const code = params.get('code')
      if (!code) {
        const installationId = params.get('installation_id')
        if (!installationId || !/^\d+$/.test(installationId) || Number(installationId) <= 0 || !authorizationUrlValue) {
          showError('GitHub did not return a valid installation. Start a new connection from your workspace.')
          return
        }
        try {
          const authorizationUrl = new URL(authorizationUrlValue)
          if (authorizationUrl.origin !== 'https://github.com' || authorizationUrl.searchParams.get('state') !== state) {
            throw new Error()
          }
          sessionStorage.setItem('reviewpilot.github.installationId', installationId)
          const setupAction = params.get('setup_action')
          if (setupAction === 'install' || setupAction === 'update') {
            sessionStorage.setItem('reviewpilot.github.setupAction', setupAction)
          }
          window.location.replace(authorizationUrl.href)
        } catch {
          showError('The GitHub authorization link is invalid. Start a new connection from your workspace.')
        }
        return
      }

      // OAuth during installation can return the code and installation together.
      const installationId = params.get('installation_id') ?? sessionStorage.getItem('reviewpilot.github.installationId')
      if (!installationId || !/^\d+$/.test(installationId) || Number(installationId) <= 0) {
        showError('The GitHub installation was not retained. Start a new connection from your workspace.')
        return
      }

      window.history.replaceState(null, '', '/github/callback')
      setMessage('Confirming account ownership and saving your connection...')
      try {
        const setupAction = params.get('setup_action') ?? sessionStorage.getItem('reviewpilot.github.setupAction')
        await githubRequest<ConnectionResponse>(getToken, '/callback', {
          method: 'POST',
          body: JSON.stringify({
            installation_id: Number(installationId),
            code,
            state,
            ...(setupAction ? { setup_action: setupAction } : {}),
          }),
        })
        clearPending()
        window.location.replace('/')
      } catch (callbackError) {
        clearPending()
        setError(callbackError instanceof Error ? callbackError.message : 'Could not finish GitHub authorization.')
      }
    }

    void finishAuthorization()
  }, [getToken, isLoaded])

  return (
    <main className="workspace-page">
      <header className="workspace-header">
        <a className="wordmark workspace-wordmark" href="/" aria-label="ReviewPilot home">
          <span className="brand-mark"><GitPullRequest size={19} strokeWidth={2.2} /></span>
          <span>reviewpilot<span className="wordmark-period">.</span></span>
        </a>
      </header>
      <section className="workspace-content" aria-live="polite">
        <p className="form-kicker">GITHUB CONNECTION</p>
        <h1>{error ? 'Connection not completed.' : 'Finishing setup.'}</h1>
        <p className="workspace-description">{error || message}</p>
        {error && <a className="primary-btn callback-return" href="/">Return to workspace</a>}
      </section>
      <footer className="workspace-footer"><span>REVIEWPILOT</span><span>BUILT FOR BETTER SOFTWARE</span></footer>
    </main>
  )
}

function ProtectedGitHubCallback() {
  const { isLoaded, isSignedIn } = useAuth()
  if (!isLoaded) return <div className="auth-loading" role="status">Loading your workspace...</div>
  if (!isSignedIn) {
    const returnTo = `${window.location.pathname}${window.location.search}`
    return <Navigate to={`/sign-in?redirect_url=${encodeURIComponent(returnTo)}`} replace />
  }
  return <GitHubCallback />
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
      <Route path="/github/callback" element={<ProtectedGitHubCallback />} />
      <Route path="/" element={<ProtectedWorkspace />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
