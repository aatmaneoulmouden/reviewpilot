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
  assert.ok(html.includes('Recommended action: Validate input'))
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
