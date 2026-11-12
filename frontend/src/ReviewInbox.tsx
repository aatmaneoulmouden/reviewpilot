import { useRef, useState } from 'react'

export type ReviewStatus = 'Queued' | 'Running' | 'Completed' | 'Failed'

export type InboxReview = {
  id: string
  repository: string
  pullRequestNumber: number
  title: string
  status: ReviewStatus
  commit_sha: string
  retry_of_review_id?: string | null
  trigger_source?: 'manual_retry' | 'webhook' | 'legacy'
  analysis_verified: boolean
  prompt_version?: string | null
  finding_schema_version?: 1 | 2 | null
  review_mode?: 'diff-only' | 'repository-aware' | null
  summary: string | null
  error_message: string | null
  findings: {
    id: string
    severity: 'High' | 'Medium' | 'Low'
    category: string
    confidence: number | null
    file_path: string | null
    start_line: number | null
    end_line: number | null
    title: string
    explanation: string
    recommended_action: string
    evidence?: string | null
    impact?: string | null
    code_url?: string | null
  }[]
}

export type RetryResult = { review_id: string; status: ReviewStatus }

function AttemptLink({ id, children }: { id: string; children: string }) {
  return <a className="text-link" href={`#review-${id}`} onClick={() => {
    const detail = document.getElementById(`review-${id}`)
    if (detail instanceof HTMLDetailsElement) detail.open = true
  }}>{children}</a>
}

export function retryErrorMessage(error: unknown): string {
  if (error instanceof Error) {
    if (error.name === 'TimeoutError' || error.name === 'AbortError' || error instanceof TypeError) {
      return 'Could not confirm the retry. Check your connection and try again; the same request will reuse any saved attempt.'
    }
    return error.message
  }
  return 'Could not request a retry. Please try again.'
}

function RetryAction({ review, child, onRetry }: {
  review: InboxReview
  child?: InboxReview
  onRetry: (id: string) => Promise<RetryResult>
}) {
  const inFlight = useRef(false)
  const [pending, setPending] = useState(false)
  const [accepted, setAccepted] = useState<RetryResult>()
  const [error, setError] = useState('')
  const status = child?.status ?? accepted?.status
  const target = child?.id ?? accepted?.review_id

  async function submit() {
    if (inFlight.current || target) return
    inFlight.current = true
    setPending(true)
    setError('')
    try {
      setAccepted(await onRetry(review.id))
    } catch (cause) {
      setError(retryErrorMessage(cause))
    } finally {
      inFlight.current = false
      setPending(false)
    }
  }

  return <div aria-busy={pending}>
    <button type="button" className="secondary-btn" onClick={submit} disabled={pending || !!target}>
      {pending ? 'Requesting retry…' : 'Retry Review'}
    </button>
    {status && <p className="review-notice" role="status">
      {status === 'Queued' ? 'Retry queued.' : status === 'Running' ? 'Retry is processing.' : `Retry status: ${status}.`}
      {child && <> <AttemptLink id={child.id}>View retry attempt</AttemptLink></>}
    </p>}
    {error && <p className="api-message" role="alert">{error}</p>}
  </div>
}

const statusClasses: Record<ReviewStatus, string> = {
  Queued: 'queued',
  Running: 'running',
  Completed: 'completed',
  Failed: 'failed',
}

export function reviewStatusLabel(review: InboxReview): string {
  if (review.status === 'Completed') {
    if (!review.analysis_verified) return 'Analysis unverified / unavailable'
    return review.findings.length ? 'Completed with findings' : 'Completed with no findings'
  }
  return review.status === 'Failed' ? 'Failed / processing unavailable' : review.status
}

const historicalField = 'Unavailable for this historical review.'

function FindingCard({ finding, review }: {
  finding: InboxReview['findings'][number]
  review: InboxReview
}) {
  const { start_line: start, end_line: end } = finding
  const location = start == null ? '' : `:${start}${end != null && end !== start ? `–${end}` : ''}`
  const codeUrl = finding.code_url
  const showLink = codeUrl?.startsWith(`https://github.com/${review.repository}/blob/${review.commit_sha}/`)
    && /^[a-f0-9]{40}$/.test(review.commit_sha)
    && /^[A-Za-z0-9-]+\/[A-Za-z0-9_.-]+$/.test(review.repository)
  const fallback = review.finding_schema_version === 2 ? 'Unavailable.' : historicalField

  return <details className="finding-card">
    <summary>
      <span className={`badge severity-${finding.severity.toLowerCase()}`}>{finding.severity}</span>
      <strong>{finding.title}</strong>
      {finding.category && <span className="finding-category">{finding.category}</span>}
      <span className="expand-chevron" aria-hidden="true">⌄</span>
    </summary>
    <div className="finding-body">
      {finding.file_path && <code>{finding.file_path}{location}</code>}
      {showLink && <a className="text-link" href={codeUrl ?? undefined} target="_blank" rel="noreferrer">View code at reviewed commit ↗</a>}
      {finding.confidence != null && <p>AI confidence estimate: {Math.round(finding.confidence * 100)}%</p>}
      <p>{finding.explanation}</p>
      <h4>Evidence</h4>
      <p>{finding.evidence ?? fallback}</p>
      <h4>Potential impact</h4>
      <p>{finding.impact ?? fallback}</p>
      <div className="recommendation">
        <h4>Recommendation</h4>
        <p>{finding.recommended_action}</p>
      </div>
    </div>
  </details>
}

type ReviewInboxProps = {
  reviews?: InboxReview[]
  loading?: boolean
  error?: string
  loaded?: boolean
  onRefresh?: () => void
  onRetry?: (id: string) => Promise<RetryResult>
  compact?: boolean
}

export function ReviewInbox({ reviews = [], loading = false, error = '', loaded = true, onRefresh, onRetry, compact = false }: ReviewInboxProps) {
  const ids = new Set(reviews.map(review => review.id))
  const retries = new Map(reviews.filter(review => review.retry_of_review_id)
    .map(review => [review.retry_of_review_id, review]))
  return (
    <section className="review-inbox" aria-labelledby="review-inbox-title" aria-busy={loading}>
      <div className="repositories-heading">
        <h2 id="review-inbox-title">{compact ? 'Recent reviews' : 'Review inbox'}</h2>
        <span>{reviews.length} {reviews.length === 1 ? 'review' : 'reviews'}</span>
      </div>
      <p className="repository-empty">{compact ? 'Five most recent reviews.' : 'Latest 100 reviews from your monitored repositories. Dates are not provided by the API.'}</p>
      {compact && <a className="text-link" href="/reviews">View all reviews →</a>}
      {onRefresh && <button type="button" className="secondary-btn" onClick={onRefresh} disabled={loading}>
        {loading ? 'Refreshing...' : error ? 'Retry loading reviews' : 'Refresh reviews'}
      </button>}
      {loading && <p className="repository-empty" role="status">Loading reviews...</p>}
      {error && <p className="api-message" role="alert">Could not load reviews: {error}</p>}
      {loaded && !error && !loading && reviews.length === 0 ? (
        <div className="empty-state"><span className="empty-symbol">↗</span><h3>No reviews to display yet.</h3><p>Monitor a repository, then open or update a pull request to see its review here.</p><a className="secondary-btn" href="/repositories">Manage repositories</a></div>
      ) : reviews.length > 0 ? (
        <ul className="review-inbox-list">
          {reviews.map((review) => (
            <li key={review.id} className="review-inbox-row">
              <details className="review-detail" id={`review-${review.id}`}>
                <summary className="review-row-summary">
                  <span className="review-row-icon" aria-hidden="true">⑂</span>
                  <span className="review-inbox-meta"><strong>{review.title || 'Pull request review'}</strong><span>{review.repository}{review.pullRequestNumber ? ` · #${review.pullRequestNumber}` : ''}{review.commit_sha ? ` · Commit ${review.commit_sha.slice(0, 7)}` : ''}</span></span>
                  <span className={`badge review-status ${review.status === 'Completed' && !review.analysis_verified ? 'unverified' : statusClasses[review.status] || 'unverified'}`} aria-label={`Review status: ${reviewStatusLabel(review)}`}>
                    {reviewStatusLabel(review)}
                  </span>
                  <span className="findings-count">{review.status === 'Completed' && review.analysis_verified ? `${review.findings.length} findings` : '—'}</span>
                  <span className="expand-chevron" aria-hidden="true">⌄</span>
                </summary>
                <div className="review-result">
                  <div className="detail-heading"><h3>Review details</h3><a className="text-link" href={`https://github.com/${review.repository}/pull/${review.pullRequestNumber}`} target="_blank" rel="noreferrer">Open pull request ↗</a></div>
                  {review.trigger_source === 'manual_retry' && <p className="review-notice">
                    Manual retry.{review.retry_of_review_id && ids.has(review.retry_of_review_id) &&
                      <> <AttemptLink id={review.retry_of_review_id}>View previous attempt</AttemptLink></>}
                  </p>}
                  {review.commit_sha && <p className="commit-snapshot">Commit {review.commit_sha}</p>}
                  {review.status === 'Completed' && !review.analysis_verified && <p className="review-notice">Historical or unverified execution. No confirmed AI analysis is available.</p>}
                  {review.error_message && <p className="api-message" role="alert">{review.error_message}</p>}
                  {review.status === 'Failed' && !review.error_message && <p className="api-message" role="alert">Processing failed.</p>}
                  {review.status === 'Failed' && onRetry &&
                    <RetryAction review={review} child={retries.get(review.id)} onRetry={onRetry} />}
                  {(review.status === 'Queued' || review.status === 'Running') && <p className="review-notice">{review.status === 'Queued' ? 'Pending: this review is waiting to be processed.' : 'Processing: analysis is in progress.'} The inbox refreshes every 15 seconds.</p>}
                  {review.status === 'Completed' && review.analysis_verified && <>
                    {review.summary && <div className="analysis-summary"><p className="form-kicker">AI REVIEW SUMMARY</p><p>{review.summary}</p></div>}
                    <p className="review-notice">AI-generated findings are advisory and may contain errors. Review the supporting evidence and verify issues before making code changes.</p>
                    <p className="repository-empty">{review.review_mode === 'repository-aware'
                      ? 'Reviewed the changed-file diff with selected repository context.'
                      : 'Reviewed the changed-file diff at this commit.'}</p>
                    {review.findings.length === 0
                      ? <p className="review-notice success">Analysis completed with no findings in the reviewed diff.</p>
                      : <div className="finding-list">{review.findings.map(finding =>
                          <FindingCard key={finding.id} finding={finding} review={review} />
                        )}</div>}
                  </>}
                </div>
              </details>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  )
}
