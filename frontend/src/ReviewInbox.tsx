export type ReviewStatus = 'Queued' | 'Running' | 'Completed' | 'Failed'

export type InboxReview = {
  id: string
  repository: string
  pullRequestNumber: number
  title: string
  status: ReviewStatus
}

const statusClasses: Record<ReviewStatus, string> = {
  Queued: 'queued',
  Running: 'running',
  Completed: 'completed',
  Failed: 'failed',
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
                <span>{review.repository} · #{review.pullRequestNumber}</span>
              </div>
              <span className={`badge review-status ${statusClasses[review.status]}`} aria-label={`Review status: ${review.status}`}>
                {review.status}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  )
}
