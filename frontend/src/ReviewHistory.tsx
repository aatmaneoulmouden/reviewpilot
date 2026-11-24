import { useEffect, useRef, useState } from 'react'
import {
  ReviewInbox, versionLabel, type Decision, type DecisionInput, type DecisionPage, type InboxReview,
  type RetryResult, type ReviewStatus, type ReviewVersion,
} from './ReviewInbox'

type GetToken = () => Promise<string | null>
type ApiRequest = <T>(getToken: GetToken, path: string, init?: RequestInit) => Promise<T>
type HistoryRow = {
  id: string; repository: string; repository_id: string; pull_request_number: number; title: string
  status: ReviewStatus; commit_sha: string; base_sha: string | null; created_at: string
  version: ReviewVersion | null; retry_of_review_id: string | null; trigger_source: InboxReview['trigger_source']
}
type ReviewResponse = Omit<InboxReview, 'pullRequestNumber'> & { pull_request_number: number }
type Page = { reviews: HistoryRow[]; next_cursor: string | null; repositories?: RepositoryOption[] }
type RepositoryOption = { id: string; name: string }

export function historyQuery(filters: URLSearchParams, cursor?: string): string {
  const params = new URLSearchParams(filters)
  params.set('view', 'history')
  params.set('limit', '20')
  if (cursor) params.set('cursor', cursor)
  return params.toString()
}

function requestError(error: unknown): string {
  return error instanceof Error ? error.message : 'Please try again.'
}

function DateLabel({ date }: { date: string }) {
  return <time dateTime={date}>{new Date(date).toLocaleString()}</time>
}

export function HistoryRows({ rows, onSelect }: { rows: HistoryRow[]; onSelect: (id: string) => void }) {
  return <ul className="review-inbox-list">{rows.map(row => <li className="review-inbox-row history-row" key={row.id}>
    <button className="text-link history-open" type="button" onClick={() => onSelect(row.id)}>
      {row.title} · {row.repository} #{row.pull_request_number}
    </button>
    <p><span className={`badge review-status ${row.status.toLowerCase()}`}>{row.status}</span> {versionLabel(row.version)}{row.trigger_source === 'manual_retry' ? ' · Manual retry' : ''}</p>
    <p>Head <code>{row.commit_sha.slice(0, 7)}</code>{row.base_sha && <> · Base <code>{row.base_sha.slice(0, 7)}</code></>}
      {' · '}<DateLabel date={row.created_at} /></p>
  </li>)}</ul>
}

function RelatedAttempts({ path, getToken, api, onSelect }: {
  path: string; getToken: GetToken; api: ApiRequest; onSelect: (id: string) => void
}) {
  const [rows, setRows] = useState<HistoryRow[]>([])
  const [next, setNext] = useState<string | null>(null)
  const [opened, setOpened] = useState(false)
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  const busy = useRef(false)

  async function load(cursor?: string) {
    if (busy.current) return
    busy.current = true
    setPending(true)
    setError('')
    setOpened(true)
    try {
      const suffix = cursor ? `?cursor=${encodeURIComponent(cursor)}` : ''
      const data = await api<Page>(getToken, `${path}/versions${suffix}`)
      setRows(previous => cursor ? [...previous, ...data.reviews] : data.reviews)
      setNext(data.next_cursor)
    } catch (cause) {
      setRows([])
      setNext(null)
      setError(requestError(cause))
    } finally {
      busy.current = false
      setPending(false)
    }
  }

  const groups = new Map<string, HistoryRow[]>()
  for (const row of rows) {
    const key = row.version?.id ?? row.id
    groups.set(key, [...(groups.get(key) ?? []), row])
  }
  const sorted = [...groups.values()].sort((a, b) => {
    const left = a[0].version?.created_at ?? a[0].created_at
    const right = b[0].version?.created_at ?? b[0].created_at
    return right.localeCompare(left) || (b[0].version?.id ?? b[0].id).localeCompare(a[0].version?.id ?? a[0].id)
  })

  return <section aria-label="Pull request versions and attempts" aria-busy={pending} className="history-related">
    <button type="button" className="secondary-btn" disabled={pending} aria-expanded={opened}
      onClick={() => opened ? (setOpened(false), setRows([]), setNext(null), setError('')) : void load()}>
      {opened ? 'Hide versions and attempts' : 'View versions and attempts'}
    </button>
    {pending && <p role="status">Loading versions…</p>}
    {opened && error && <p className="api-message" role="alert">{error}</p>}
    {opened && sorted.map(group => <div key={group[0].version?.id ?? group[0].id}>
      <h3>{versionLabel(group[0].version)}</h3>
      <HistoryRows rows={group} onSelect={onSelect} />
    </div>)}
    {opened && next && <button type="button" className="secondary-btn" disabled={pending}
      onClick={() => void load(next)}>Load older attempts</button>}
  </section>
}

function SelectedReport({ id, getToken, api, onSelect }: {
  id: string; getToken: GetToken; api: ApiRequest; onSelect: (id: string) => void
}) {
  const path = `/api/reviews/${encodeURIComponent(id)}`
  const [review, setReview] = useState<InboxReview>()
  const [error, setError] = useState('')
  const [refresh, setRefresh] = useState(0)
  const [exporting, setExporting] = useState(false)
  const [exportNotice, setExportNotice] = useState('')
  const [exportError, setExportError] = useState('')
  const exportBusy = useRef(false)

  useEffect(() => {
    let active = true
    let timer: ReturnType<typeof setTimeout>
    const controller = new AbortController()
    async function load() {
      try {
        const report = await api<ReviewResponse>(getToken, path, { signal: controller.signal })
        if (active) {
          setReview({ ...report, pullRequestNumber: report.pull_request_number })
          setError('')
        }
      } catch (cause) {
        if (active) { setReview(undefined); setError(requestError(cause)) }
      } finally {
        if (active) timer = setTimeout(() => { void load() }, 15_000)
      }
    }
    void load()
    return () => { active = false; controller.abort(); clearTimeout(timer) }
  }, [api, getToken, path, refresh])

  function protectedRequest<T>(url: string, options?: RequestInit): Promise<T> {
    return api<T>(getToken, url, options).catch(cause => {
      if ([401, 403, 404].includes((cause as { status?: number })?.status ?? 0)) {
        setReview(undefined)
        setError(requestError(cause))
      }
      throw cause
    })
  }

  async function download() {
    if (exportBusy.current) return
    exportBusy.current = true
    setExporting(true)
    setExportError('')
    setExportNotice('')
    try {
      const data = await protectedRequest<unknown>(`${path}/export`)
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = /^[0-9a-f-]{36}$/i.test(id) ? `review-${id}.json` : 'review.json'
      document.body.append(link)
      try { link.click() } finally { link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000) }
      setExportNotice('Download started.')
    } catch (cause) {
      setExportError(requestError(cause))
    } finally {
      exportBusy.current = false
      setExporting(false)
    }
  }

  if (!review) return error ? <>
    <p role="alert" className="api-message">{error}</p>
    <button className="secondary-btn" type="button" onClick={() => setRefresh(value => value + 1)}>Reload report</button>
  </> : <p role="status">Loading report…</p>

  return <>
    <div className="history-toolbar">
      <button type="button" className="secondary-btn" disabled={exporting} onClick={() => void download()}>
        {exporting ? 'Preparing download…' : 'Download report JSON'}
      </button>
      {exportNotice && <p role="status">{exportNotice}</p>}
      {exportError && <p className="api-message" role="alert">{exportError}</p>}
    </div>
    {review.retry_of_review_id && <button type="button" className="text-link"
      onClick={() => onSelect(review.retry_of_review_id!)}>View previous attempt</button>}
    <ReviewInbox expanded reviews={[review]} onSelectAttempt={onSelect} onRefresh={() => setRefresh(value => value + 1)}
      onRetry={async () => {
        try {
          return await api<RetryResult>(getToken, `${path}/retry`, { method: 'POST', signal: AbortSignal.timeout(30_000) })
        } finally { setRefresh(value => value + 1) }
      }}
      decisions={{
        load: (finding: string, before?: number) => protectedRequest<DecisionPage>(
          `${path}/findings/${encodeURIComponent(finding)}/history${before ? `?before=${before}` : ''}`),
        save: (finding: string, input: DecisionInput) => protectedRequest<Decision>(
          `${path}/findings/${encodeURIComponent(finding)}/disposition`, {
            method: 'POST', body: JSON.stringify(input), signal: AbortSignal.timeout(30_000),
          }),
      }} />
    <RelatedAttempts path={path} getToken={getToken} api={api} onSelect={onSelect} />
  </>
}

export function reviewFromSearch(search: string): string | undefined {
  const id = new URLSearchParams(search).get('review')
  return id && /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(id) ? id : undefined
}

export function ReviewHistory({ api, getToken, refreshKey, initialReview }: {
  api: ApiRequest; getToken: GetToken; refreshKey: string; initialReview?: string
}) {
  const [filters, setFilters] = useState('')
  const [cursors, setCursors] = useState<string[]>([])
  const [page, setPage] = useState<Page>()
  const [repos, setRepos] = useState<RepositoryOption[]>([])
  const [selected, setSelected] = useState<string | undefined>(initialReview)
  const [error, setError] = useState('')
  const [pending, setPending] = useState(true)
  const [refresh, setRefresh] = useState(0)
  const titleRef = useRef<HTMLHeadingElement>(null)
  const resultsRef = useRef<HTMLHeadingElement>(null)
  const cursor = cursors[cursors.length - 1]
  const isDetail = selected !== undefined

  useEffect(() => {
    if (isDetail) return
    let active = true
    let timer: ReturnType<typeof setTimeout>
    const controller = new AbortController()
    async function load() {
      try {
        const query = historyQuery(new URLSearchParams(filters), cursor)
        const result = await api<Page>(getToken, `/api/reviews?${query}`, { signal: controller.signal })
        if (active) { setPage(result); setRepos(result.repositories ?? []); setError('') }
      } catch (cause) {
        if (active) { setPage(undefined); setRepos([]); setError(requestError(cause)) }
      } finally {
        if (active) { setPending(false); timer = setTimeout(() => { void load() }, 15_000) }
      }
    }
    setPending(true)
    setPage(undefined)
    setError('')
    void load()
    return () => { active = false; controller.abort(); clearTimeout(timer) }
  }, [api, getToken, refreshKey, filters, cursor, refresh, isDetail])

  useEffect(() => {
    if (selected) titleRef.current?.focus()
  }, [selected])

  return <section className="review-inbox history-panel" aria-labelledby="history-title">
    <h2 id="history-title" ref={titleRef} tabIndex={-1}>Review history</h2>
    {selected && <div className="history-toolbar">
      <button type="button" className="secondary-btn" onClick={() => { setSelected(undefined); titleRef.current?.focus() }}>
        Back to search results
      </button>
    </div>}
    {selected && <SelectedReport key={selected} id={selected} api={api} getToken={getToken} onSelect={setSelected} />}
    <div hidden={isDetail}>
      <form className="history-filters" onSubmit={event => {
        event.preventDefault()
        const values = new FormData(event.currentTarget)
        const params = new URLSearchParams()
        for (const [key, value] of values) if (typeof value === 'string' && value.trim()) {
          params.set(key, key.startsWith('created_') ? new Date(`${value}T00:00:00`).toISOString() : value.trim())
        }
        setCursors([])
        setFilters(params.toString())
        setRefresh(value => value + 1)
        resultsRef.current?.focus()
      }} onReset={() => { setCursors([]); setFilters(''); setRefresh(value => value + 1) }}>
        <label>Search by repository, PR number or head SHA
          <input type="search" name="q" placeholder="Repository, #PR or commit SHA" maxLength={100} pattern="[A-Za-z0-9#\/_ .\-]+" />
        </label>
        <label>Repository<select name="repository_id"><option value="">All repositories</option>
          {repos.map(repo => <option key={repo.id} value={repo.id}>{repo.name}</option>)}
        </select></label>
        <label>Pull request number<input type="number" name="pr_number" min={1} max={2147483647} /></label>
        <label>Processing status<select name="status"><option value="">All statuses</option>
          {['Queued', 'Running', 'Completed', 'Partial', 'Failed'].map(status => <option key={status}>{status}</option>)}
        </select></label>
        <label>Version state<select name="version_state"><option value="">All versions</option>
          <option value="current">Current</option><option value="superseded">Superseded</option>
          <option value="unclassified">Unclassified</option>
        </select></label>
        <label>Finding severity<select name="severity"><option value="">All severities</option>
          {['High', 'Medium', 'Low'].map(value => <option key={value}>{value}</option>)}
        </select></label>
        <label>Finding category<select name="category"><option value="">All categories</option>
          {['Correctness', 'Security', 'Reliability', 'Test Adequacy'].map(value => <option key={value}>{value}</option>)}
        </select></label>
        <label>Created on or after<input type="date" name="created_from" /></label>
        <label>Created before<input type="date" name="created_to" /></label>
        <div className="history-toolbar">
          <button type="submit" className="primary-btn">Search reviews</button>
          <button type="reset" className="secondary-btn">Clear filters</button>
        </div>
      </form>
      <section aria-labelledby="history-results" aria-busy={pending}>
        <h3 id="history-results" tabIndex={-1} ref={resultsRef}>Search results</h3>
        {pending && <p role="status">Loading reviews…</p>}
        {error && <p role="alert" className="api-message">{error}</p>}
        {error && <button className="secondary-btn" type="button" onClick={() => setRefresh(value => value + 1)}>Retry search</button>}
        {page && (!page.reviews.length ? <p>No reviews match these filters.</p> : <HistoryRows rows={page.reviews} onSelect={setSelected} />)}
        <nav className="history-toolbar" aria-label="Review history pages">
          <button type="button" className="secondary-btn" disabled={!cursor || pending}
            onClick={() => { setCursors(values => values.slice(0, -1)); resultsRef.current?.focus() }}>Previous page</button>
          <span role="status">Page {cursors.length + 1}</span>
          <button type="button" className="secondary-btn" disabled={!page?.next_cursor || pending}
            onClick={() => { if (page?.next_cursor) setCursors(values => [...values, page.next_cursor!]); resultsRef.current?.focus() }}>Next page</button>
        </nav>
      </section>
    </div>
  </section>
}
