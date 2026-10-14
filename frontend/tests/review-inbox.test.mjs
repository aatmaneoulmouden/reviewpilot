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
const context = vm.createContext({ React, exports: {} })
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
