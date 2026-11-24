import { useEffect, useState, type FormEvent } from 'react'

type GetToken = () => Promise<string | null>
type Api = <T>(getToken: GetToken, path: string, init?: RequestInit) => Promise<T>
type Repository = { id: number; full_name: string }
type Policy = {
  status: string
  automatic_execution: boolean
  policy: { version: number; duration_days: number; effective_at: string } | null
}
type Preview = {
  pull_request_number: number
  record_counts: Record<string, number>
  eligibility: string
  retained: string[]
  external: string[]
}
type AuditPage = {
  events: { id: string; created_at: string; action: string; outcome: string; tool: string | null }[]
  next_before: string | null
}

const label = (code: string) => code.replace(/_/g, ' ')
const denied = (error: unknown) => [401, 403, 404].includes((error as { status?: number })?.status ?? 0)

export function Governance({ repositories, getToken, api }: {
  repositories: Repository[]; getToken: GetToken; api: Api
}) {
  const [allowed, setAllowed] = useState(false)
  const [selected, setSelected] = useState<number>()
  const repo = repositories.find(item => item.id === selected) ?? repositories[0]

  useEffect(() => {
    const controller = new AbortController()
    api<{ repository_governance: boolean }>(getToken, '/api/governance/access', { signal: controller.signal })
      .then(result => { if (!controller.signal.aborted) setAllowed(result.repository_governance) })
      .catch(() => { if (!controller.signal.aborted) setAllowed(false) })
    return () => controller.abort()
  }, [getToken, api])

  if (!allowed || !repo) return null
  return <section className="panel account-panel" aria-labelledby="governance-heading">
    <h2 id="governance-heading">Data governance</h2>
    <label htmlFor="governance-repo">Repository</label>{' '}
    <select id="governance-repo" value={repo.id} onChange={event => setSelected(Number(event.target.value))}>
      {repositories.map(item => <option value={item.id} key={item.id}>{item.full_name}</option>)}
    </select>
    <RepositoryGovernance key={repo.id} repo={repo} getToken={getToken} api={api} />
  </section>
}

function RepositoryGovernance({ repo, getToken, api }: { repo: Repository; getToken: GetToken; api: Api }) {
  const root = `/api/governance/repositories/${repo.id}`
  const [policy, setPolicy] = useState<Policy>()
  const [audit, setAudit] = useState<AuditPage>()
  const [preview, setPreview] = useState<Preview>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [pr, setPr] = useState('')
  const [days, setDays] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    const options = { signal: controller.signal }
    Promise.all([api<Policy>(getToken, `${root}/retention`, options),
      api<AuditPage>(getToken, `${root}/audit-events`, options)])
      .then(([policy, events]) => {
        if (!controller.signal.aborted) { setPolicy(policy); setAudit(events) }
      })
      .catch(() => { if (!controller.signal.aborted) setError('Governance information is unavailable for this repository.') })
    return () => controller.abort()
  }, [api, getToken, root])

  function showError(error: unknown) {
    if (denied(error)) {
      setPolicy(undefined)
      setAudit(undefined)
      setPreview(undefined)
      setError('Governance information is unavailable. Select the repository again after checking access.')
    } else {
      setError('The request failed. Try again.')
    }
  }

  async function loadMore() {
    if (!audit?.next_before) return
    setBusy(true)
    setError('')
    try {
      const page = await api<AuditPage>(getToken, `${root}/audit-events?before=${encodeURIComponent(audit.next_before)}`)
      setAudit({ events: [...audit.events, ...page.events], next_before: page.next_before })
    } catch (error) {
      showError(error)
    } finally {
      setBusy(false)
    }
  }

  async function check(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    setError('')
    setPreview(undefined)
    try {
      const query = days ? `?hypothetical_days=${encodeURIComponent(days)}` : ''
      setPreview(await api<Preview>(getToken, `${root}/pull-requests/${encodeURIComponent(pr)}/deletion-preview${query}`))
    } catch (error) {
      if ((error as { status?: number })?.status === 404) {
        setPreview(undefined)
        // The same response also covers grant loss. Reauthorize before retaining the displayed data.
        try { await api<Policy>(getToken, `${root}/retention`) } catch (failure) {
          showError(failure)
          return
        }
        setError('No review history target was found for that pull request.')
      } else {
        showError(error)
      }
    } finally {
      setBusy(false)
    }
  }

  return <>
    {error && <p role="alert">{error}</p>}
    {!error && !policy && <p role="status">Loading governance information…</p>}
    {policy && <>
      <h3>Retention</h3>
      <p>Policy status: {label(policy.status)}. API execution setting: {policy.automatic_execution ? 'enabled' : 'disabled'}.</p>
      {policy.policy && <p>Version {policy.policy.version} retains attempts for {policy.policy.duration_days} days from creation.
        Effective {new Date(policy.policy.effective_at).toLocaleString()}.</p>}
      <h3>Preview review history deletion</h3>
      <p>Preview the effect on all ReviewPilot review versions for one pull request. A completed deletion stops future reviews for that pull request.</p>
      <form onSubmit={check} aria-busy={busy}>
        <label htmlFor="governance-pr">Pull request number</label>{' '}
        <input id="governance-pr" type="number" required min="1" max="2147483647" value={pr}
          onChange={event => { setPr(event.target.value); setPreview(undefined) }} disabled={busy} />{' '}
        <label htmlFor="governance-days">Hypothetical retention days (optional)</label>{' '}
        <input id="governance-days" type="number" min="1" max="36500" value={days}
          onChange={event => { setDays(event.target.value); setPreview(undefined) }} disabled={busy} />{' '}
        <button type="submit" className="secondary-btn" disabled={busy}>Preview deletion</button>
      </form>
      {preview && <div role="status">
        <p>Pull request #{preview.pull_request_number}: {label(preview.eligibility)}.</p>
        <ul>{Object.entries(preview.record_counts).map(([type, count]) => <li key={type}>{label(type)}: {count}</li>)}</ul>
        <p>Retained: {preview.retained.join(', ')}.</p>
        <p>Outside application cleanup: {preview.external.join(', ')}.</p>
      </div>}
    </>}
    {audit && <>
      <h3>Security audit history</h3>
      {audit.events.length ? <ul>{audit.events.map(event => <li key={event.id}>
        <time dateTime={event.created_at}>{new Date(event.created_at).toLocaleString()}</time>
        {' · '}{label(event.action)}{event.tool && ` (${event.tool})`}{' · '}{label(event.outcome)}
      </li>)}</ul> : <p>No audit events in this scope.</p>}
      {audit.next_before && <button type="button" className="secondary-btn" disabled={busy} onClick={loadMore}>Load older events</button>}
    </>}
  </>
}
