import { SignIn, SignUp, UserButton, useAuth, useUser } from '@clerk/react'
import {
  ArrowUpRight,
  GitBranch,
  GitPullRequest,
  Github,
  ShieldCheck,
  Sparkles,
} from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Navigate, Route, Routes, useLocation, Link } from 'react-router-dom'
import { ReviewInbox, type RetryResult, type InboxReview } from './ReviewInbox'
import { AppLayout, Overview } from './Dashboard'
import { MonitoringSettings } from './MonitoringPolicy'
import { ReviewHistory, reviewFromSearch } from './ReviewHistory'
import { Governance } from './Governance'
import { NotificationSettings } from './NotificationSettings'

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

type MonitoredRepositoriesResponse = {
  repositories: Pick<Repository, 'id' | 'full_name'>[]
}

async function apiRequest<T>(getToken: () => Promise<string | null>, path: string, init: RequestInit = {}): Promise<T> {
  const token = await getToken()
  if (!token) throw new Error('Your ReviewPilot session has expired. Sign in again to continue.')

  const headers = new Headers(init.headers)
  headers.set('Authorization', `Bearer ${token}`)
  if (init.body) headers.set('Content-Type', 'application/json')

  const response = await fetch(path, { ...init, headers, cache: 'no-store' })
  if (!response.ok) {
    const payload = await response.json().catch(() => null) as { detail?: string } | null
    throw Object.assign(new Error(payload?.detail || `Request failed (${response.status}).`), { status: response.status })
  }
  try {
    return await response.json() as T
  } catch {
    throw new Error('The ReviewPilot API returned an invalid response. Please try again or contact support.')
  }
}

async function githubRequest<T>(getToken: () => Promise<string | null>, path: string, init: RequestInit = {}): Promise<T> {
  return apiRequest<T>(getToken, `/api/github${path}`, init)
}

function ConnectedReviewInbox({ refreshKey, overview }: { refreshKey: string; overview?: { monitored: number | null; connection: React.ReactNode; repositories: React.ReactNode } }) {
  const { getToken } = useAuth()
  const [reviews, setReviews] = useState<InboxReview[]>([])
  const [loading, setLoading] = useState(true)
  const [loaded, setLoaded] = useState(false)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    setReviews([])
    setLoaded(false)
  }, [getToken, refreshKey])

  useEffect(() => {
    let active = true
    let timer: ReturnType<typeof setTimeout>

    async function loadReviews() {
      setLoading(true)
      setError('')
      try {
        const result = await apiRequest<{ reviews: (Omit<InboxReview, 'pullRequestNumber'> & { pull_request_number: number })[] }>(getToken, '/api/reviews')
        if (!active) return
        setReviews(result.reviews.map((review) => ({
          ...review,
          pullRequestNumber: review.pull_request_number,
          analysis_verified: review.analysis_verified === true,
          findings: review.findings ?? [],
        })))
        setLoaded(true)
      } catch (loadError) {
        if (active) {
          setReviews([])
          setLoaded(false)
          setError(loadError instanceof Error ? loadError.message : 'Please try again.')
        }
      } finally {
        if (active) {
          setLoading(false)
          timer = setTimeout(() => { void loadReviews() }, 15000)
        }
      }
    }

    void loadReviews()
    return () => { active = false; clearTimeout(timer) }
  }, [getToken, refreshKey, attempt])

  if (overview) return <Overview {...overview} reviews={reviews} loaded={loaded} loading={loading} error={error} onRefresh={() => setAttempt((current) => current + 1)} />

  async function retryReview(id: string) {
    try {
      return await apiRequest<RetryResult>(getToken, `/api/reviews/${encodeURIComponent(id)}/retry`, {
        method: 'POST', signal: AbortSignal.timeout(30000),
      })
    } finally {
      setAttempt((current) => current + 1)
    }
  }

  return <ReviewInbox onRetry={retryReview} reviews={reviews} loading={loading} loaded={loaded} error={error}
    onRefresh={() => setAttempt((current) => current + 1)} />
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
  const { pathname: page, search } = useLocation()
  const linkedReview = page === '/reviews' ? reviewFromSearch(search) : undefined
  const isRepositories = page === '/repositories'
  const isSettings = page === '/settings'
  const [connection, setConnection] = useState<ConnectionResponse | null>(null)
  const [repositories, setRepositories] = useState<Repository[]>([])
  const [selectedIds, setSelectedIds] = useState<number[]>([])
  const [savedIds, setSavedIds] = useState<number[]>([])
  const [monitoredRepositories, setMonitoredRepositories] = useState<MonitoredRepositoriesResponse['repositories']>([])
  const [selectionLoaded, setSelectionLoaded] = useState(false)
  const [saveMessage, setSaveMessage] = useState('')
  const [totalRepositories, setTotalRepositories] = useState(0)
  const [repoPage, setRepoPage] = useState(1)
  const [hasMoreRepositories, setHasMoreRepositories] = useState(false)
  const [loading, setLoading] = useState(true)
  const [action, setAction] = useState<'connect' | 'disconnect' | 'repositories' | 'save' | null>(null)
  const [error, setError] = useState('')
  const [repositoryError, setRepositoryError] = useState('')
  const [pageError, setPageError] = useState('')
  const [saveError, setSaveError] = useState('')
  const [repositoriesLoading, setRepositoriesLoading] = useState(false)
  const [loadAttempt, setLoadAttempt] = useState(0)

  useEffect(() => {
    let active = true

    async function loadWorkspace() {
      setLoading(true)
      setError('')
      setRepositoryError('')
      setPageError('')
      setSaveError('')
      setSaveMessage('')
      setSelectionLoaded(false)
      clearRepositories()
      try {
        const current = await githubRequest<ConnectionResponse>(getToken, '/connection')
        if (!active) return
        setConnection(current)
        setLoading(false)
        if (current.connected && current.health === 'healthy') {
          setRepositoriesLoading(true)
          try {
            const [result, monitored] = await Promise.all([
              githubRequest<RepositoriesResponse>(getToken, '/repositories?page=1&per_page=30'),
              apiRequest<MonitoredRepositoriesResponse>(getToken, '/api/repositories/monitored'),
            ])
            if (!active) return
            const ids = monitored.repositories.map((repo) => repo.id)
            setSelectedIds(ids)
            setSavedIds(ids)
            setMonitoredRepositories(monitored.repositories)
            setSelectionLoaded(true)
            setRepositories(result.repositories)
            setTotalRepositories(result.total_count)
            setRepoPage(result.page)
            setHasMoreRepositories(result.has_more)
          } catch (loadError) {
            if (active) setRepositoryError(loadError instanceof Error ? loadError.message : 'Could not load repositories.')
          } finally {
            if (active) setRepositoriesLoading(false)
          }
        }
      } catch (loadError) {
        if (active) setError(loadError instanceof Error ? loadError.message : 'Could not load GitHub data.')
      } finally {
        if (active) setLoading(false)
      }
    }

    void loadWorkspace()
    return () => { active = false }
  }, [getToken, loadAttempt])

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

  function isAccessFailure(error: unknown) {
    return error instanceof Error && 'status' in error
      && typeof error.status === 'number' && [401, 403, 404, 409, 503].includes(error.status)
  }

  function clearRepositories() {
    setRepositories([])
    setSelectedIds([])
    setSavedIds([])
    setMonitoredRepositories([])
    setSelectionLoaded(false)
    setTotalRepositories(0)
    setHasMoreRepositories(false)
  }

  async function disconnectGitHub() {
    setAction('disconnect')
    setError('')
    try {
      const result = await githubRequest<ConnectionResponse>(getToken, '/connection', { method: 'DELETE' })
      setConnection(result)
      clearRepositories()
      setSaveMessage('')
    } catch (disconnectError) {
      setError(disconnectError instanceof Error ? disconnectError.message : 'Could not disconnect GitHub.')
    } finally {
      setAction(null)
    }
  }

  async function loadMoreRepositories() {
    setAction('repositories')
    setPageError('')
    try {
      const result = await githubRequest<RepositoriesResponse>(
        getToken, `/repositories?page=${repoPage + 1}&per_page=30`,
      )
      setRepositories((current) => [...current, ...result.repositories])
      setTotalRepositories(result.total_count)
      setRepoPage(result.page)
      setHasMoreRepositories(result.has_more)
    } catch (repositoryError) {
      const message = repositoryError instanceof Error ? repositoryError.message : 'Could not load more repositories.'
      if (isAccessFailure(repositoryError)) {
        clearRepositories()
        setRepositoryError(message)
      } else {
        setPageError(message)
      }
    } finally {
      setAction(null)
    }
  }

  function toggleRepository(id: number) {
    setSelectedIds((current) => current.includes(id) ? current.filter((value) => value !== id) : [...current, id])
    setSaveError('')
    setSaveMessage('')
  }

  async function saveRepositories() {
    setAction('save')
    setSaveError('')
    setSaveMessage('')
    try {
      const result = await apiRequest<MonitoredRepositoriesResponse>(getToken, '/api/repositories/monitored', {
        method: 'PUT',
        body: JSON.stringify({ repository_ids: selectedIds }),
      })
      const ids = result.repositories.map((repo) => repo.id)
      setSelectedIds(ids)
      setSavedIds(ids)
      setMonitoredRepositories(result.repositories)
      setSaveMessage(ids.length === 0 ? 'Selection saved. No repositories are being monitored.' : 'Monitored repositories saved.')
    } catch (saveError) {
      const message = saveError instanceof Error ? saveError.message : 'Could not save monitored repositories.'
      if (isAccessFailure(saveError)) {
        clearRepositories()
        setRepositoryError(message)
      } else {
        setSaveError(message)
      }
    } finally {
      setAction(null)
    }
  }

  const selectionChanged = selectedIds.length !== savedIds.length || selectedIds.some((id) => !savedIds.includes(id))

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

  const connectionPanel = (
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
                disabled={loading || repositoriesLoading || action !== null}
              >
                {action === 'connect' ? 'Opening GitHub...' : action === 'disconnect' ? 'Disconnecting...' : githubConnected ? 'Disconnect GitHub' : 'Connect GitHub'}
              </button>
              <button type="button" className="secondary-btn" onClick={() => setLoadAttempt(current => current + 1)} disabled={loading || repositoriesLoading || action !== null || selectionChanged}>Refresh connection</button>
            </div>

            {error && <p className="api-message" role="alert">{error}</p>}
            {!loading && error && (
              <button type="button" className="secondary-btn" onClick={() => setLoadAttempt((current) => current + 1)}>
                Retry connection
              </button>
            )}

            {loading && <p className="repository-empty" role="status">Loading GitHub connection...</p>}
          </div>
        </div>
  )
  const repositoryPanel = (
    <div className="panel repository-panel">
            {!loading && githubConnected && health === 'healthy' && (
              <section className="repositories-section" aria-label="Accessible repositories" aria-busy={repositoriesLoading || action === 'save' || action === 'repositories'}>
                <div className="repositories-heading">
                  <h3>Repositories to monitor</h3>
                  <span>{selectionLoaded ? `${repositories.length} of ${totalRepositories}` : ''}</span>
                </div>
                {repositoriesLoading ? (
                  <p className="repository-empty" role="status">Loading accessible repositories and monitored selection...</p>
                ) : repositoryError ? (
                  <div className="repository-state">
                    <p className="api-message" role="alert">Could not load repositories: {repositoryError}</p>
                    <button type="button" className="secondary-btn" onClick={() => setLoadAttempt((current) => current + 1)} disabled={action !== null}>
                      Retry loading repositories
                    </button>
                  </div>
                ) : selectionLoaded && repositories.length === 0 ? (
                  <div className="repository-state">
                    <p className="repository-empty">No accessible repositories. Grant repository access to the ReviewPilot GitHub App, then refresh.</p>
                    <button type="button" className="secondary-btn" onClick={() => setLoadAttempt((current) => current + 1)} disabled={action !== null}>Refresh repositories</button>
                  </div>
                ) : selectionLoaded ? (
                  <div className="repo-list">
                    {repositories.map((repo) => (
                      <div key={repo.id} className={`repo-row ${selectedIds.includes(repo.id) ? 'selected' : ''}`}>
                        <input
                          type="checkbox"
                          aria-label={`Monitor ${repo.full_name}`}
                          checked={selectedIds.includes(repo.id)}
                          onChange={() => toggleRepository(repo.id)}
                          disabled={!selectionLoaded || action !== null}
                        />
                        <div className="repo-meta">
                          <span className="repo-icon"><GitBranch size={16} /></span>
                          <div>
                            <a href={repo.html_url} target="_blank" rel="noreferrer">{repo.full_name}</a>
                            <span>{repo.description || [repo.language, repo.default_branch ? `Default: ${repo.default_branch}` : null].filter(Boolean).join(' · ') || 'Repository'}</span>
                          </div>
                        </div>
                        <div className="repo-badges">
                          {selectionLoaded && (
                            <span className={`badge ${savedIds.includes(repo.id) ? 'active' : 'muted'}`}>
                              {savedIds.includes(repo.id) ? 'Currently monitored' : 'Not monitored'}
                            </span>
                          )}
                          {selectedIds.includes(repo.id) !== savedIds.includes(repo.id) && <span className="badge pending">{selectedIds.includes(repo.id) ? 'Will monitor' : 'Will stop monitoring'} · Unsaved</span>}
                          <span className="badge muted">{repo.private ? 'Private' : 'Public'}</span>
                          <span className={`badge ${repo.archived || repo.disabled ? 'muted' : 'active'}`}>
                            {repo.archived ? 'Archived' : repo.disabled ? 'Disabled' : 'Available'}
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                ) : null}
                {selectionLoaded && !repositoriesLoading && !repositoryError && (
                  <>
                    {savedIds.length === 0 && <p className="repository-empty">No repositories are currently monitored. Select repositories and save to start monitoring.</p>}
                    {pageError && <p className="api-message" role="alert">Could not load more repositories: {pageError}</p>}
                    {hasMoreRepositories && (
                      <button type="button" className="secondary-btn load-more-btn" onClick={loadMoreRepositories} disabled={action !== null}>
                        {action === 'repositories' ? 'Loading more repositories...' : pageError ? 'Retry loading more repositories' : 'Load more repositories'}
                      </button>
                    )}
                    <div className="repository-save">
                      <p className="repository-empty">{selectedIds.length} selected. Save changes to start or stop monitoring repositories.</p>
                      <button type="button" className="primary-btn" onClick={saveRepositories}
                        disabled={!selectionLoaded || action !== null || !selectionChanged}>
                        {action === 'save' ? 'Saving...' : saveError ? 'Retry saving selection' : 'Save monitored repositories'}
                      </button>
                      {action === 'save' && <p className="repository-empty" role="status">Saving monitored repositories...</p>}
                      {saveError && <p className="api-message" role="alert">Could not save selection: {saveError} Your changes are kept; retry saving.</p>}
                      {selectionChanged && action !== 'save' && <p className="repository-empty" role="status">You have unsaved changes.</p>}
                      {saveMessage && <p className="repository-empty" role="status">{saveMessage}</p>}
                    </div>
                  </>
                )}
              </section>
            )}
      {!loading && (!githubConnected || health !== 'healthy') && <div className="empty-state"><GitBranch size={26} /><h3>Repositories need a healthy connection</h3><p>Connect or restore your GitHub installation to manage monitoring.</p></div>}
    </div>
  )
  const monitoredSummary = <section className="panel monitored-summary"><div className="section-heading"><h2>Monitored repositories</h2><Link to="/repositories">Manage repositories →</Link></div>
    {!selectionLoaded ? <p className="repository-empty">{repositoriesLoading ? 'Loading monitored repositories…' : 'Monitoring data unavailable. Open Repositories to check your connection.'}</p>
      : savedIds.length === 0 ? <div className="empty-state"><GitBranch size={24} /><h3>Your next review starts here</h3><p>Select repositories to start monitoring pull requests.</p><Link className="secondary-btn" to="/repositories">Choose repositories</Link></div>
      : <><p className="repository-empty">{savedIds.length} repositories monitored</p>{monitoredRepositories.slice(0, 5).map(repo => <div className="summary-repo" key={repo.id}><GitBranch size={16} /><span>{repo.full_name}</span><span className="badge active">Monitored</span></div>)}<p className="repository-empty">Showing up to five saved monitored repositories.</p></>}
  </section>
  return <AppLayout email={user?.primaryEmailAddress?.emailAddress}>
    {isRepositories ? <>{connectionPanel}{repositoryPanel}
      {health === 'healthy' && selectionLoaded && monitoredRepositories.length > 0 &&
        <MonitoringSettings repositories={monitoredRepositories} getToken={getToken} api={apiRequest} />}
    </> : isSettings ? <>
      <section className="panel account-panel"><p className="form-kicker">ACCOUNT</p><h2>Your workspace account</h2><p>Manage your profile, security, and sign-in preferences with Clerk.</p><div className="account-row"><UserButton /><div><strong>{user?.fullName || 'ReviewPilot account'}</strong><span>{user?.primaryEmailAddress?.emailAddress}</span></div></div></section>
      <NotificationSettings api={apiRequest} getToken={getToken}
        verifiedEmail={user?.primaryEmailAddress?.verification?.status === 'verified'
          ? user.primaryEmailAddress.emailAddress : undefined} />
      {connectionPanel}
      {health === 'healthy' && selectionLoaded && monitoredRepositories.length > 0 &&
        <Governance repositories={monitoredRepositories} getToken={getToken} api={apiRequest} />}
    </> : page === '/reviews' ? <ReviewHistory api={apiRequest} getToken={getToken} initialReview={linkedReview}
      key={`${linkedReview ?? ''}:${connection?.connected ?? false}:${savedIds.join(',')}`}
      refreshKey={`${connection?.connected ?? false}:${savedIds.join(',')}`} /> : <ConnectedReviewInbox key={connection?.connected ? 'connected' : 'disconnected'} refreshKey={`${connection?.connected ?? false}:${savedIds.join(',')}`} overview={page === '/' ? { monitored: selectionLoaded ? savedIds.length : null, connection: connectionPanel, repositories: monitoredSummary } : undefined} />}
  </AppLayout>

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
  const { isLoaded, isSignedIn, userId } = useAuth()
  const location = useLocation()

  if (!isLoaded) return <div className="auth-loading" role="status">Loading your workspace...</div>
  if (isSignedIn) return <Workspace key={userId} />
  const attempt = reviewFromSearch(location.search)
  const signIn = location.pathname === '/reviews' && attempt
    ? `/sign-in?redirect_url=${encodeURIComponent(`/reviews?review=${attempt}`)}`
    : '/sign-in'
  return <Navigate to={signIn} replace />
}

export default function App() {
  return (
    <Routes>
      <Route path="/sign-in/*" element={<AuthLayout mode="sign-in" />} />
      <Route path="/sign-up/*" element={<AuthLayout mode="sign-up" />} />
      <Route path="/github/callback" element={<ProtectedGitHubCallback />} />
      <Route path="/*" element={<ProtectedWorkspace />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
