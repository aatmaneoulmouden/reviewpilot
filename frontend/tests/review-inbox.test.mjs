import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'
import ts from 'typescript'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

const source = readFileSync(new URL('../src/ReviewInbox.tsx', import.meta.url), 'utf8')
const code = ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.React },
}).outputText
const context = vm.createContext({ React, require: name => { assert.equal(name, 'react'); return React }, exports: {} })
vm.runInContext(code, context)
const { ReviewInbox } = context.exports

test('inbox displays the four backend review statuses with distinct styles', () => {
  const statuses = ['Queued', 'Running', 'Completed', 'Failed']
  const html = renderToStaticMarkup(React.createElement(ReviewInbox, {
    reviews: statuses.map((status, index) => ({
      id: String(index), repository: 'team/project', pullRequestNumber: index + 1, title: `Review ${index + 1}`, status,
    })),
  }))
  for (const status of statuses.filter((status) => status !== 'Completed')) {
    assert.ok(html.includes(`review-status ${status.toLowerCase()}`))
    assert.ok(html.includes(`Review status: ${status}`))
  }
  assert.ok(html.includes('Analysis unverified / unavailable'))
  assert.ok(!html.includes('Completed with no findings'))
  assert.ok(html.includes('team/project'))
  assert.ok(!html.includes('No reviews to display yet.'))
})

test('inbox has an empty state without fabricated reviews', () => {
  const html = renderToStaticMarkup(React.createElement(ReviewInbox))
  assert.ok(html.includes('No reviews to display yet.'))
  assert.ok(!html.includes('review-status'))
})


function renderReview(overrides) {
  return renderToStaticMarkup(React.createElement(ReviewInbox, {
    reviews: [{ id: '1', repository: 'team/project', pullRequestNumber: 1, title: 'Review',
      status: 'Completed', commit_sha: 'a'.repeat(40), analysis_verified: true,
      summary: 'Reviewed the diff', findings: [], error_message: null, ...overrides }],
  }))
}

test('confirmed empty analysis is distinct from historical, queued and running execution', () => {
  const html = renderReview({})
  assert.ok(html.includes('Completed with no findings'))
  assert.ok(html.includes('Analysis completed with no findings in the reviewed diff.'))
  assert.ok(html.includes('Reviewed the diff'))
  for (const overrides of [{ analysis_verified: false }, { status: 'Queued' }, { status: 'Running' }, { status: 'Failed' }]) {
    const other = renderReview(overrides)
    assert.ok(!other.includes('Completed with no findings'))
    assert.ok(!other.includes('Reviewed the diff'))
    assert.ok(!other.includes('No issues found'))
  }
})

test('persisted findings, snapshot and actionable errors render as escaped text', () => {
  const html = renderReview({ findings: [{ id: 'f1', severity: 'High', file_path: 'app.py',
    start_line: 2, end_line: 3, title: '<script>unsafe</script>', explanation: 'Concrete issue',
    recommended_action: 'Validate input' }] })
  assert.ok(html.includes('Completed with findings'))
  assert.ok(html.includes('app.py:2–3'))
  assert.ok(html.includes('Commit aaaaaaa'))
  assert.ok(!html.includes('<script>'))
  assert.ok(html.includes('Recommendation</h4><p>Validate input'))
  const failed = renderReview({ status: 'Failed', error_message: 'Configure model on the worker.' })
  assert.ok(failed.includes('Failed / processing unavailable'))
  assert.ok(failed.includes('Configure model on the worker.'))
})

test('IT-004 renders genuine backend API evidence with application field mapping', () => {
  const payload = JSON.parse(readFileSync(new URL('../../docs/testing/evidence/inbox-response.json', import.meta.url), 'utf8'))
  const reviews = payload.reviews.map(review => ({ ...review, pullRequestNumber: review.pull_request_number }))
  const html = renderToStaticMarkup(React.createElement(ReviewInbox, { reviews }))
  for (const phrase of ['Analysis unverified / unavailable', 'Completed with no findings', 'Completed with findings', 'Unsafe division',
    'Analysis completed with no findings in the reviewed diff.', 'Pending:', 'Processing:', 'Failed / processing unavailable']) {
    assert.ok(html.includes(phrase), phrase)
  }
  assert.ok(!html.includes('UNVERIFIED-CONTENT'))
  assert.ok(html.includes('octocat/project · #1'))
})

test('REQ-005 renders priority order, model confidence, evidence, impact and pinned code', () => {
  const sha = 'a'.repeat(40)
  const codeUrl = `https://github.com/team/project/blob/${sha}/src/space%20%23.py#L2-L3`
  const finding = { id: 'f1', severity: 'High', category: 'Reliability', confidence: 0.87654,
    title: 'First finding', file_path: 'src/space #.py', start_line: 2, end_line: 3,
    explanation: 'A request can fail.', evidence: '<img src=x onerror=alert(1)>',
    impact: 'The request may stop midway.', recommended_action: 'Handle the rejected request.',
    code_url: codeUrl }
  const html = renderReview({ finding_schema_version: 2, review_mode: 'repository-aware', findings: [
    finding, { ...finding, id: 'f2', severity: 'Medium', category: 'Test Adequacy', title: 'Second finding' },
    { ...finding, id: 'f3', severity: 'Low', category: 'Correctness', title: 'Third finding' },
  ] })
  assert.match(html, /severity-high.*First finding.*severity-medium.*Second finding.*severity-low.*Third finding/)
  for (const phrase of ['Reliability', 'Test Adequacy', 'Correctness', 'AI confidence estimate: 88%',
    'src/space #.py:2–3', 'Evidence', 'Potential impact', finding.impact, finding.recommended_action,
    'AI-generated findings are advisory', 'selected repository context']) {
    assert.ok(html.includes(phrase), phrase)
  }
  assert.ok(html.includes(`href="${codeUrl}" target="_blank" rel="noreferrer">View code at reviewed commit`))
  assert.ok(html.includes('&lt;img src=x onerror=alert(1)&gt;'))
  assert.doesNotMatch(html, /<img|tabindex="-1"/i)
  assert.match(html, /<details class="finding-card"><summary>/)
})

test('REQ-005 renders historical fields honestly and omits untrusted or stale code links', () => {
  const finding = { id: 'legacy', severity: 'Low', category: 'Historical category', confidence: null,
    title: 'Historical finding', explanation: 'Historical explanation', recommended_action: 'Inspect the issue.' }
  for (const code_url of ['javascript:alert(1)', 'https://github.com/team/project/blob/main/app.py#L1',
    `https://github.com/team/other/blob/${'a'.repeat(40)}/app.py#L1`,
    `https://github.com/team/project/blob/${'b'.repeat(40)}/app.py#L1`]) {
    const html = renderReview({ findings: [{ ...finding, code_url }] })
    assert.equal(html.match(/Unavailable for this historical review\./g)?.length, 2)
    assert.match(html, /Historical explanation/)
    assert.doesNotMatch(html, /undefined|View code at reviewed commit|AI confidence estimate/)
  }
  const css = readFileSync(new URL('../src/styles.css', import.meta.url), 'utf8')
  assert.match(css, /:focus-visible\s*\{[^}]*outline:\s*3px solid/)
})

const failedReview = { id: 'parent', repository: 'team/project', pullRequestNumber: 1,
  title: 'Review', status: 'Failed', findings: [] }
const queuedRetry = { ...failedReview, id: 'child', status: 'Queued',
  retry_of_review_id: failedReview.id, trigger_source: 'manual_retry' }

test('T027: only failed review details show the retry button', () => {
  const reviews = ['Queued', 'Running', 'Completed', 'Failed'].map(status => ({ ...failedReview, id: status, status }))
  const html = renderToStaticMarkup(React.createElement(ReviewInbox, { reviews, onRetry: async () => {} }))
  assert.equal(html.match(/>Retry Review<\/button>/g)?.length, 1)
  assert.match(html, /id="review-Failed".*>Retry Review<\/button>/)
  assert.doesNotMatch(renderToStaticMarkup(React.createElement(ReviewInbox, { reviews })), /Retry Review/)
})

test('T029: linked retry shows its current status and a path to both attempts', () => {
  for (const [status, message] of [['Queued', 'Retry queued.'], ['Running', 'Retry is processing.']]) {
    const html = renderToStaticMarkup(React.createElement(ReviewInbox, {
      reviews: [failedReview, { ...queuedRetry, status }], onRetry: async () => {},
    }))
    assert.match(html, /<button[^>]*disabled=""[^>]*>Retry Review<\/button>/)
    assert.ok(html.includes(message))
    assert.match(html, /href="#review-child">View retry attempt/)
    assert.match(html, /href="#review-parent">View previous attempt/)
    assert.match(html, /Manual retry\./)
  }
})

// Exercise the async handler with the same render/state harness style as the
// dashboard tests. SSR alone cannot click a rendered button.
function retryAction(onRetry) {
  let cursor = 0
  const states = []
  const hooks = {
    useRef: value => {
      const index = cursor++
      return states[index] ??= { current: value }
    },
    useState: initial => {
      const index = cursor++
      if (!(index in states)) states[index] = initial
      return [states[index], value => { states[index] = value }]
    },
  }
  const react = { createElement: (type, props, ...children) => ({ type, props, children }) }
  const runtime = vm.createContext({ React: react, require: () => hooks, exports: {}, Error, TypeError })
  vm.runInContext(code, runtime)
  const flatten = node => !node || typeof node !== 'object' ? []
    : Array.isArray(node) ? node.flatMap(flatten) : [node, ...node.children.flatMap(flatten)]
  const tree = runtime.exports.ReviewInbox({ reviews: [failedReview], onRetry })
  const action = flatten(tree).find(node => node.type?.name === 'RetryAction')
  return () => {
    cursor = 0
    const rendered = action.type(action.props)
    const parts = flatten(rendered)
    return { button: parts.find(node => node.type === 'button'), parts }
  }
}

test('T028: an in-flight retry disables the action and drops a second click', async () => {
  let finish
  const pending = new Promise(resolve => { finish = resolve })
  let calls = 0
  const render = retryAction(id => {
    assert.equal(id, failedReview.id)
    calls++
    return pending
  })
  const idle = render().button
  const request = idle.props.onClick()
  const loading = render().button
  assert.equal(loading.props.disabled, true)
  assert.match(loading.children[0], /Requesting retry/)
  await idle.props.onClick()
  assert.equal(calls, 1)
  finish({ review_id: queuedRetry.id, status: 'Queued' })
  await request
  assert.equal(render().button.props.disabled, true)
  assert.ok(render().parts.some(node => node.props?.role === 'status' && node.children.includes('Retry queued.')))
})

test('T030: retry announces safe server reasons and actionable network errors', async () => {
  for (const message of ['Review unavailable. Check your GitHub access.', 'Installation AI review quota exceeded.',
    'The pull request is closed or merged.', 'GitHub pull request state is temporarily unavailable.',
    'The retry was saved, but the queue is temporarily unavailable.']) {
    const render = retryAction(async () => { throw new Error(message) })
    await render().button.props.onClick()
    assert.ok(render().parts.some(node => node.props?.role === 'alert' && node.children.includes(message)))
    assert.equal(render().button.props.disabled, false)
  }
  const render = retryAction(async () => { throw new TypeError('Failed to fetch') })
  await render().button.props.onClick()
  assert.ok(render().parts.some(node => node.props?.role === 'alert' &&
    node.children.some(message => typeof message === 'string' && message.includes('reuse any saved attempt'))))
})

const toolRun = {
  id: 'run1', tool: 'bandit', version: '1.7.9', configuration: 'python-changed-v1',
  executor_profile: 'fixture', status: 'completed', truncated: false,
  started_at: '2026-11-12T12:00:00Z', completed_at: '2026-11-12T12:00:01Z',
  diagnostics: [
    { id: 'e1', rule: 'B506', path: 'app.py', line: 2, message: '<img src=x onerror=alert(1)>' },
    { id: 'e2', rule: 'B506', path: 'other.py', line: 3, message: 'Unmatched tool output' },
  ],
}
const validationFinding = {
  id: 'f1', severity: 'High', category: 'Security', confidence: 0.91, title: 'Unsafe YAML loader',
  file_path: 'app.py', start_line: 2, end_line: 2, explanation: 'Unsafe loader.',
  recommended_action: 'Choose a safe loader.',
}

function renderValidation(assessment, runs = [toolRun], reason = 'tools_completed') {
  return renderReview({
    findings: [{ ...validationFinding, validation: assessment }],
    validation: { status: 'completed', reason, runs, policy: 'python-validation-v1',
      incomplete_coverage: true, snapshot: { commit_sha: 'a'.repeat(40) } },
  })
}

test('independent validation links only matching evidence and keeps confidence separate', () => {
  const html = renderValidation({ status: 'validated', reason: 'matching_rule', applicable_tools: ['bandit'],
    supporting_ids: ['e1'], contradictory_ids: [] })
  assert.match(html, /<details class="finding-card"><summary>Independent tool validation:/)
  assert.match(html, /Validation status: <strong>Validated<\/strong>/)
  assert.match(html, /AI confidence estimate: 91%/)
  assert.match(html, /bandit 1\.7\.9 · B506/)
  assert.match(html, /<code>app.py:2<\/code>/)
  assert.ok(html.includes('Unmatched tool output'))
  assert.ok(html.includes('1 tool attempted.') && html.includes('1 validated · 0 unvalidated'))
  assert.ok(!html.split('Supporting tool evidence')[1].includes('Unmatched tool output'))
  assert.ok(!html.includes('<img '))
  assert.ok(html.includes('&lt;img '))
  assert.ok(html.includes('python-changed-v1') && /datetime=/i.test(html))
})

test('validation timeout and outside coverage show distinct reasons', () => {
  const timeout = renderValidation({ status: 'unvalidated', reason: 'tool_timed_out', applicable_tools: ['bandit'],
    supporting_ids: [], contradictory_ids: [] }, [{ ...toolRun, status: 'timed_out', diagnostics: [] }], 'tool_incomplete')
  assert.match(timeout, /Validation status: <strong>Unvalidated<\/strong>/)
  assert.ok(timeout.includes('The applicable tool timed out.') && timeout.includes('Timed out'))
  const unsupported = renderValidation({ status: 'not_applicable', reason: 'outside_coverage', applicable_tools: [],
    supporting_ids: [], contradictory_ids: [] })
  assert.match(unsupported, /Validation status: <strong>Not applicable<\/strong>/)
  assert.ok(unsupported.includes('Outside the supported Python rule or file coverage.'))
})

test('historical findings display no validation status claim', () => {
  const html = renderReview({ findings: [validationFinding] })
  assert.ok(html.includes('Independent validation was not recorded for this review.'))
  assert.ok(html.includes('Validation status: Not recorded.'))
  assert.ok(!html.includes('Supporting tool evidence'))
})

test('dashboard can display explicit opposing evidence if a policy supplies it', () => {
  const html = renderValidation({ status: 'contradicted', reason: 'opposing_rule', applicable_tools: ['bandit'],
    supporting_ids: [], contradictory_ids: ['e1'] })
  assert.match(html, /Validation status: <strong>Contradicted<\/strong>/)
  assert.match(html, /Contradictory tool evidence.*bandit 1\.7\.9 · B506/)
})

test('partial findings and scheduled validation retry have distinct accessible status', () => {
  const partial = renderReview({
    status: 'Partial',
    findings: [{ id: 'f1', severity: 'High', title: 'Preserved finding', explanation: 'Evidence',
      recommended_action: 'Check input', file_path: 'app.py', start_line: 2, end_line: 2 }],
    recovery: { current_stage: 'validation', unavailable_sections: ['validation'], next_retry_at: null },
  })
  assert.match(partial, /aria-label="Review status: Partial review"/)
  assert.match(partial, /role="status">Independent validation did not complete/)
  assert.match(partial, /Preserved finding/)
  assert.doesNotMatch(partial, /Retry Review/)
  const scheduled = renderReview({ status: 'Queued', analysis_verified: false, recovery: {
    current_stage: 'validation', next_retry_at: '2026-11-12T12:00:00Z', unavailable_sections: [],
  } })
  assert.match(scheduled, /aria-label="Review status: Retry scheduled"/)
  assert.match(scheduled, /Automatic retry for independent validation is eligible after/)
  assert.match(scheduled, /<time dateTime="2026-11-12T12:00:00Z">/i)
})
