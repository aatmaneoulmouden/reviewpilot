import { UserButton } from '@clerk/react'
import { Activity, AlertCircle, ChevronLeft, ChevronRight, GitBranch, GitPullRequest, LayoutDashboard, Settings, ShieldCheck } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { NavLink, Navigate, useLocation } from 'react-router-dom'
import { ReviewInbox, type InboxReview } from './ReviewInbox'

const pages = [
  { path: '/', title: 'Overview', description: 'A clear view of your review activity.', icon: LayoutDashboard },
  { path: '/repositories', title: 'Repositories', description: 'Choose where ReviewPilot keeps a second set of eyes.', icon: GitBranch },
  { path: '/reviews', title: 'Reviews', description: 'Explore AI findings from your monitored pull requests.', icon: GitPullRequest },
  { path: '/settings', title: 'Settings', description: 'Manage your account and GitHub connection.', icon: Settings },
]

export function AppLayout({ children, email }: { children: ReactNode; email?: string }) {
  const [collapsed, setCollapsed] = useState(false)
  const location = useLocation()
  const page = pages.find(item => item.path === location.pathname)
  if (!page) return <Navigate to="/" replace />
  return <div className={`dashboard-shell ${collapsed ? 'sidebar-collapsed' : ''}`}>
    <a className="skip-link" href="#dashboard-main">Skip to content</a>
    <aside className="dashboard-sidebar">
      <NavLink to="/" className="dashboard-brand" aria-label="ReviewPilot home"><span className="brand-mark"><GitPullRequest size={19} /></span><span className="brand-name">reviewpilot<span className="wordmark-period">.</span></span></NavLink>
      <p className="sidebar-label">WORKSPACE</p>
      <nav aria-label="Workspace navigation">{pages.map(({ path, title, icon: Icon }) => <NavLink key={path} to={path} end title={collapsed ? title : undefined} className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}><Icon size={18} /><span>{title}</span></NavLink>)}</nav>
      <div className="sidebar-bottom"><div className="sidebar-note"><ShieldCheck size={19} /><strong>Review with clarity</strong><p>A second set of eyes for every pull request.</p></div><button className="collapse-btn" onClick={() => setCollapsed(value => !value)} aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'} aria-expanded={!collapsed}>{collapsed ? <ChevronRight size={17} /> : <ChevronLeft size={17} />}<span>Collapse sidebar</span></button></div>
    </aside>
    <div className="dashboard-body"><header className="dashboard-header"><div className="breadcrumb">Workspace <span>/</span> <strong>{page.title}</strong></div><div className="dashboard-user"><span>{email}</span><UserButton /></div></header>
      <main id="dashboard-main" className="dashboard-main"><div className="page-heading"><p className="form-kicker">YOUR WORKSPACE</p><h1>{page.title}</h1><p>{page.description}</p></div>{children}<footer className="dashboard-footer"><span>ReviewPilot</span><span>Built for better software</span></footer></main>
    </div>
  </div>
}

export function dashboardMetrics(reviews: InboxReview[]) {
  return {
    recent: reviews.length,
    findings: reviews.filter(review => (review.status === 'Completed' || review.status === 'Partial') && review.analysis_verified).reduce((sum, review) => sum + review.findings.length, 0),
    unavailable: reviews.filter(review => review.status === 'Failed' || (review.status === 'Completed' && !review.analysis_verified)).length,
  }
}

function StatCard({ label, value, detail, icon }: { label: string; value: number | null; detail: string; icon: ReactNode }) {
  return <section className="stat-card"><div><span>{label}</span>{icon}</div><strong>{value ?? '—'}</strong><p>{value === null ? 'Data unavailable' : detail}</p></section>
}

export function Overview({ monitored, reviews, loaded, loading, error, connection, repositories, onRefresh }: { monitored: number | null; reviews: InboxReview[]; loaded: boolean; loading: boolean; error: string; connection: ReactNode; repositories: ReactNode; onRefresh: () => void }) {
  const metrics = dashboardMetrics(reviews)
  const available = loaded && !error
  return <>
    <div className="stats-grid">
      <StatCard label="Monitored repositories" value={monitored} detail="Saved monitoring selection" icon={<GitBranch size={18} />} />
      <StatCard label="Recent reviews" value={available ? metrics.recent : null} detail="Latest 100 reviews" icon={<GitPullRequest size={18} />} />
      <StatCard label="Total findings" value={available ? metrics.findings : null} detail="Verified findings from recent reviews" icon={<Activity size={18} />} />
      <StatCard label="Failed or unavailable" value={available ? metrics.unavailable : null} detail="Failed or unverified recent reviews" icon={<AlertCircle size={18} />} />
    </div>
    <div className="overview-grid"><div><ReviewInbox reviews={reviews.slice(0, 5)} loading={loading} loaded={loaded} error={error} onRefresh={onRefresh} compact /></div><div className="overview-aside">{connection}{repositories}</div></div>
  </>
}
