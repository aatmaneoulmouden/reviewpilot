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
}

export function ReviewInbox({ reviews = [], loading = false, error = '', loaded = true, onRefresh }: ReviewInboxProps) {
  return (
    <section className="review-inbox" aria-labelledby="review-inbox-title" aria-busy={loading}>
      <div className="repositories-heading">
        <h2 id="review-inbox-title">Review inbox</h2>
        <span>{reviews.length} {reviews.length === 1 ? 'review' : 'reviews'}</span>
      </div>
      <p className="repository-empty">Latest 100 reviews from your monitored repositories.</p>
      {onRefresh && <button type="button" className="secondary-btn" onClick={onRefresh} disabled={loading}>
        {loading ? 'Refreshing...' : error ? 'Retry loading reviews' : 'Refresh reviews'}
      </button>}
      {loading && <p className="repository-empty" role="status">Loading reviews...</p>}
      {error && <p className="api-message" role="alert">Could not load reviews: {error}</p>}
      {loaded && !error && !loading && reviews.length === 0 ? (
        <p className="repository-empty">No reviews to display yet.</p>
      ) : reviews.length > 0 ? (
        <ul className="review-inbox-list">
          {reviews.map((review) => (
            <li key={review.id} className="review-inbox-row">
              <div className="review-inbox-meta">
                <strong>{review.title}</strong>
                <span>{review.repository} · #{review.pullRequestNumber} · Commit {review.commit_sha?.slice(0, 7)}</span>
                {review.status === 'Completed' && !review.analysis_verified && (
                  <p>Historical or unverified execution. No confirmed AI analysis is available.</p>
                )}
                {review.status === 'Failed' && <p role="alert">{review.error_message || 'Processing failed. Request a new review.'}</p>}
                {review.status === 'Completed' && review.analysis_verified && (
                  <details>
                    <summary>View review results ({review.findings.length} findings)</summary>
                    <p>{review.summary}</p>
                    <p>Scope: changed-file diff at this commit.</p>
                    {review.findings.length === 0 ? <p>Analysis completed with no findings in the reviewed diff.</p> : (
                      <ul>{review.findings.map((finding) => (
                        <li key={finding.id}>
                          <strong>{finding.severity}: {finding.title}</strong>
                          <p>{finding.file_path}:{finding.start_line}–{finding.end_line}</p>
                          <p>{finding.explanation}</p>
                          <p>Recommended action: {finding.recommended_action}</p>
                        </li>
                      ))}</ul>
                    )}
                  </details>
                )}
              </div>
              <span className={`badge review-status ${review.status === 'Completed' && !review.analysis_verified ? 'failed' : statusClasses[review.status]}`} aria-label={`Review status: ${reviewStatusLabel(review)}`}>
                {reviewStatusLabel(review)}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  )
}
