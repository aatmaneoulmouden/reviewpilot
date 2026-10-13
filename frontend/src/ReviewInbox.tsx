export type ReviewStatus = 'Queued' | 'Running' | 'Completed' | 'Failed'

export type InboxReview = {
  id: string
  repository: string
  pullRequestNumber: number
  title: string
  status: ReviewStatus
  commit_sha: string
  analysis_verified: boolean
  summary: string | null
  error_message: string | null
  findings: {
    id: string
    severity: 'High' | 'Medium' | 'Low'
    file_path: string
    start_line: number
    end_line: number
    title: string
    explanation: string
    recommended_action: string
  }[]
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

type ReviewInboxProps = {
  reviews?: InboxReview[]
  loading?: boolean
  error?: string
  loaded?: boolean
  onRefresh?: () => void
  compact?: boolean
}

export function ReviewInbox({ reviews = [], loading = false, error = '', loaded = true, onRefresh, compact = false }: ReviewInboxProps) {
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
              <details className="review-detail">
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
                  {review.commit_sha && <p className="commit-snapshot">Commit {review.commit_sha}</p>}
                  {review.status === 'Completed' && !review.analysis_verified && <p className="review-notice">Historical or unverified execution. No confirmed AI analysis is available.</p>}
                  {review.error_message && <p className="api-message" role="alert">{review.error_message}</p>}
                  {review.status === 'Failed' && !review.error_message && <p className="api-message" role="alert">Processing failed. Request a new review.</p>}
                  {(review.status === 'Queued' || review.status === 'Running') && <p className="review-notice">{review.status === 'Queued' ? 'Pending: this review is waiting to be processed.' : 'Processing: analysis is in progress.'} The inbox refreshes every 15 seconds.</p>}
                  {review.status === 'Completed' && review.analysis_verified && <>
                    {review.summary && <div className="analysis-summary"><p className="form-kicker">AI REVIEW SUMMARY</p><p>{review.summary}</p></div>}
                    <p className="repository-empty">Scope: changed-file diff at this commit.</p>
                    {review.findings.length === 0 ? <p className="review-notice success">Analysis completed with no findings in the reviewed diff.</p> : <div className="finding-list">{review.findings.map(finding => <details className="finding-card" key={finding.id}>
                      <summary><span className={`badge severity-${finding.severity?.toLowerCase()}`}>{finding.severity || 'Severity unavailable'}</span><strong>{finding.title}</strong><span className="expand-chevron" aria-hidden="true">⌄</span></summary>
                      <div className="finding-body">{finding.file_path && <code>{finding.file_path}{finding.start_line ? `:${finding.start_line}${finding.end_line ? `–${finding.end_line}` : ''}` : ''}</code>}<p>{finding.explanation}</p><div className="recommendation"><p className="form-kicker">SUGGESTED IMPROVEMENT</p><p>Recommended action: {finding.recommended_action}</p></div></div>
                    </details>)}</div>}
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
