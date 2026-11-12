import { useRef, useState } from 'react'

export type ReviewStatus = 'Queued' | 'Running' | 'Completed' | 'Partial' | 'Failed'

type ToolDiagnostic = {
  id: string
  rule: string
  path: string
  line: number
  severity: 'LOW' | 'MEDIUM' | 'HIGH' | null
  message: string
}

type ValidationRun = {
  id: string
  tool: string
  version: string
  configuration: string
  executor_profile: string
  status: 'completed' | 'failed' | 'timed_out' | 'unavailable'
  started_at: string
  completed_at: string
  truncated: boolean
  diagnostics: ToolDiagnostic[]
}

type FindingValidation = {
  status: 'validated' | 'unvalidated' | 'contradicted' | 'not_applicable'
  reason: string
  applicable_tools: string[]
  supporting_ids: string[]
  contradictory_ids: string[]
}

type ReviewValidation = {
  status: 'disabled' | 'unavailable' | 'not_applicable' | 'completed' | 'incomplete'
  reason: string
  snapshot: { commit_sha: string }
  policy: string
  incomplete_coverage: boolean
  runs: ValidationRun[]
}

export type InboxReview = {
  id: string
  repository: string
  pullRequestNumber: number
  title: string
  status: ReviewStatus
  commit_sha: string
  retry_of_review_id?: string | null
  trigger_source?: 'manual_retry' | 'webhook' | 'reconciliation' | 'legacy'
  analysis_verified: boolean
  prompt_version?: string | null
  finding_schema_version?: 1 | 2 | null
  review_mode?: 'diff-only' | 'repository-aware' | null
  summary: string | null
  error_message: string | null
  recovery?: {
    current_stage: string | null
    next_retry_at: string | null
    unavailable_sections: 'validation'[]
    disposition: 'closed' | 'manual_retry_requires_live_authorization' | 'manual_retry_admitted' | null
  } | null
  validation?: ReviewValidation | null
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
    validation?: FindingValidation | null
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
  Partial: 'partial',
  Failed: 'failed',
}

export function reviewStatusLabel(review: InboxReview): string {
  if (review.status === 'Partial') return 'Partial review'
  if (review.status === 'Queued' && review.recovery?.next_retry_at) return 'Retry scheduled'
  if (review.status === 'Completed') {
    if (!review.analysis_verified) return 'Analysis unverified / unavailable'
    return review.findings.length ? 'Completed with findings' : 'Completed with no findings'
  }
  return review.status === 'Failed' ? 'Failed / processing unavailable' : review.status
}

const historicalField = 'Unavailable for this historical review.'

const recoveryStageLabels: Record<string, string> = {
  dispatch: 'queue dispatch', authorization: 'GitHub authorization', diff: 'diff retrieval',
  context: 'repository context', screening: 'input screening', provider: 'AI analysis',
  output: 'output verification', persistence: 'report saving', validation: 'independent validation',
}

const validationLabels = {
  validated: 'Validated',
  unvalidated: 'Unvalidated',
  contradicted: 'Contradicted',
  not_applicable: 'Not applicable',
}

const validationIcons = { validated: '✓', unvalidated: '?', contradicted: '×', not_applicable: '–' }

const stageLabels = {
  disabled: 'Disabled', unavailable: 'Unavailable', not_applicable: 'Not applicable',
  completed: 'Completed', incomplete: 'Incomplete',
}

const validationReasons: ReadonlyMap<string, string> = new Map([
  ['disabled', 'Independent validation was disabled.'],
  ['executor_unavailable', 'An approved isolated executor was unavailable.'],
  ['snapshot_unavailable', 'The reviewed snapshot could not be prepared within policy.'],
  ['outside_coverage', 'Outside the supported Python rule or file coverage.'],
  ['matching_rule', 'An independent rule matched the reported defect and location. Verify the result before acting.'],
  ['no_matching_evidence', 'The tool returned no matching evidence.'],
  ['tool_failed', 'The applicable tool failed.'],
  ['tool_timed_out', 'The applicable tool timed out.'],
  ['tool_unavailable', 'The applicable tool was unavailable.'],
  ['incomplete_output', 'The tool output was incomplete.'],
  ['tools_completed', 'The selected tools completed.'],
  ['tool_incomplete', 'One or more tool results were incomplete.'],
])

const runLabels = { completed: 'Completed', failed: 'Failed', timed_out: 'Timed out', unavailable: 'Unavailable' }

function DiagnosticList({ entries }: { entries: { run: ValidationRun; diagnostic: ToolDiagnostic }[] }) {
  return <ul>{entries.map(({ run, diagnostic }) => <li key={diagnostic.id}>
    <strong>{run.tool} {run.version} · {diagnostic.rule}</strong>
    {diagnostic.severity && <> · {diagnostic.severity}</>}
    {' · '}<code>{diagnostic.path}:{diagnostic.line}</code>
    <p>{diagnostic.message}</p>
  </li>)}</ul>
}

function FindingValidationEvidence({ finding, review }: {
  finding: InboxReview['findings'][number]; review: InboxReview
}) {
  const assessment = finding.validation
  if (!assessment) return <p>Validation status: Not recorded.</p>
  const evidence = (review.validation?.runs ?? []).flatMap(run =>
    run.diagnostics.map(diagnostic => ({ run, diagnostic })))
  const supporting = evidence.filter(({ diagnostic }) => assessment.supporting_ids.includes(diagnostic.id))
  const opposing = evidence.filter(({ diagnostic }) => assessment.contradictory_ids.includes(diagnostic.id))
  return <>
    <h4>Independent validation</h4>
    <p><span aria-hidden="true">{validationIcons[assessment.status]}</span>{' '}
      Validation status: <strong>{validationLabels[assessment.status]}</strong></p>
    <p>{validationReasons.get(assessment.reason) ?? 'No validation reason was recorded.'}</p>
    {assessment.applicable_tools.length > 0 && <p>Applicable tools: {assessment.applicable_tools.join(', ')}</p>}
    {supporting.length > 0 && <><h4>Supporting tool evidence</h4><DiagnosticList entries={supporting} /></>}
    {opposing.length > 0 && <><h4>Contradictory tool evidence</h4><DiagnosticList entries={opposing} /></>}
  </>
}

function ValidationDetails({ validation, findings }: Pick<InboxReview, 'validation' | 'findings'>) {
  if (!validation) return <p className="review-notice">Independent validation was not recorded for this review.</p>
  const counts = { validated: 0, unvalidated: 0, contradicted: 0, not_applicable: 0 }
  let notRecorded = 0
  for (const finding of findings) {
    if (finding.validation) counts[finding.validation.status]++
    else notRecorded++
  }
  return <details className="finding-card">
    <summary>Independent tool validation: {stageLabels[validation.status]}
      <span className="expand-chevron" aria-hidden="true">⌄</span>
    </summary>
    <div className="finding-body">
      <p>{validationReasons.get(validation.reason) ?? 'No validation reason was recorded.'}</p>
      <p>{validation.runs.length} {validation.runs.length === 1 ? 'tool' : 'tools'} attempted.</p>
      {findings.length > 0 && <p>{counts.validated} validated · {counts.unvalidated} unvalidated ·{' '}
        {counts.contradicted} contradicted · {counts.not_applicable} not applicable
        {notRecorded > 0 && <> · {notRecorded} not recorded</>}</p>}
      <p>Policy: {validation.policy} · Commit <code>{validation.snapshot.commit_sha}</code></p>
      {validation.incomplete_coverage && <p>Coverage is limited to selected files and rules.</p>}
      {validation.runs.map(run => <div key={run.id}>
        <h4>{run.tool} {run.version} · {runLabels[run.status]}</h4>
        <p>Configuration: {run.configuration} · Executor: {run.executor_profile}</p>
        <p><time dateTime={run.started_at}>{run.started_at}</time> to <time dateTime={run.completed_at}>{run.completed_at}</time></p>
        {run.truncated && <p>Output was incomplete or truncated.</p>}
        <p>{run.diagnostics.length} recorded {run.diagnostics.length === 1 ? 'diagnostic' : 'diagnostics'}.</p>
        {run.diagnostics.length > 0 && <DiagnosticList entries={run.diagnostics.map(diagnostic => ({ run, diagnostic }))} />}
      </div>)}
    </div>
  </details>
}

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
      <FindingValidationEvidence finding={finding} review={review} />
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
                  <span className="findings-count">{(review.status === 'Completed' || review.status === 'Partial') && review.analysis_verified ? `${review.findings.length} findings` : '—'}</span>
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
                  {(review.status === 'Queued' || review.status === 'Running') && <p className="review-notice" role="status">
                    {review.status === 'Queued' && review.recovery?.next_retry_at
                      ? <>Automatic retry for {recoveryStageLabels[review.recovery.current_stage ?? ''] ?? 'processing'} is eligible after{' '}
                        <time dateTime={review.recovery.next_retry_at}>{new Date(review.recovery.next_retry_at).toLocaleString()}</time>. Queue availability may affect timing.</>
                      : review.status === 'Queued' ? 'Pending: this review is waiting to be processed.' : 'Processing: review work is in progress.'}
                    {' '}The inbox refreshes every 15 seconds.
                  </p>}
                  {review.status === 'Partial' && <p className="review-notice" role="status">
                    Independent validation did not complete. Any available validation evidence is shown with the AI findings.
                  </p>}
                  {(review.status === 'Completed' || review.status === 'Partial') && review.analysis_verified && <>
                    {review.summary && <div className="analysis-summary"><p className="form-kicker">AI REVIEW SUMMARY</p><p>{review.summary}</p></div>}
                    <p className="review-notice">AI-generated findings are advisory and may contain errors. Review the supporting evidence and verify issues before making code changes.</p>
                    <p className="repository-empty">{review.review_mode === 'repository-aware'
                      ? 'Reviewed the changed-file diff with selected repository context.'
                      : 'Reviewed the changed-file diff at this commit.'}</p>
                    <ValidationDetails validation={review.validation} findings={review.findings} />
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
