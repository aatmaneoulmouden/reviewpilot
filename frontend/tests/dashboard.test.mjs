import assert from 'node:assert/strict'
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs'
import { createRequire } from 'node:module'
import test from 'node:test'
import vm from 'node:vm'
import ts from 'typescript'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { StaticRouter } from 'react-router-dom/server.js'

const require = createRequire(import.meta.url)
function load(file, imports = {}) {
  const source = readFileSync(new URL(`../src/${file}.tsx`, import.meta.url), 'utf8')
  const code = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.React } }).outputText
  const context = vm.createContext({ React, exports: {}, require: name => imports[name] ?? require(name) })
  vm.runInContext(code, context)
  return context.exports
}
const inbox = load('ReviewInbox')
const { AppLayout, Overview, dashboardMetrics } = load('Dashboard', {
  './ReviewInbox': inbox,
  '@clerk/react': { UserButton: () => React.createElement('button', { 'aria-label': 'Account profile' }, 'A') },
})
const review = { id: 'test', repository: 'team/project', title: 'Review', status: 'Completed', analysis_verified: true, findings: [{ id: 'f1' }] }
function render(page, child) {
  return renderToStaticMarkup(React.createElement(StaticRouter, { location: page }, React.createElement(AppLayout, {}, child)))
}
test('dashboard metrics count only confirmed completed analysis findings', () => {
  const metrics = dashboardMetrics([review, { ...review, status: 'Failed' }, { ...review, analysis_verified: false }, { ...review, status: 'Running' }, { ...review, status: 'Queued' }])
  assert.equal(metrics.recent, 5)
  assert.equal(metrics.findings, 1)
  assert.equal(metrics.unavailable, 2)
  assert.equal(dashboardMetrics([]).recent, 0)
})
test('failed dashboard fetch uses unavailable metrics instead of fabricated zeros', () => {
  const html = render('/', React.createElement(Overview, { monitored: null, reviews: [], loaded: false, loading: false, error: 'Unavailable' }))
  assert.equal((html.match(/Data unavailable/g) || []).length, 4)
  assert.ok(html.includes('Could not load reviews: Unavailable'))
})
test('activity breakdown covers every status without presenting unverified analysis as complete', () => {
  const reviews = [review, { ...review, id: 'running', status: 'Running' },
    { ...review, id: 'queued', status: 'Queued' }, { ...review, id: 'partial', status: 'Partial' },
    { ...review, id: 'failed', status: 'Failed' }, { ...review, id: 'unverified', analysis_verified: false }].map(item => ({ ...item, findings: [] }))
  const html = render('/', React.createElement(Overview, { monitored: 2, reviews, loaded: true, loading: false, error: '' }))
  assert.match(html, /activity-dot completed[^<]*<\/span>Completed<strong>1<\/strong>/)
  assert.match(html, /activity-dot running[^<]*<\/span>In progress<strong>2<\/strong>/)
  assert.match(html, /activity-dot attention[^<]*<\/span>Needs attention<strong>3<\/strong>/)
  const unavailable = render('/', React.createElement(Overview, { reviews, loaded: true, error: 'Unavailable' }))
  assert.ok(unavailable.includes('Review activity is unavailable.'))
  assert.ok(!unavailable.includes('class="activity-legend"'))
  const empty = render('/', React.createElement(Overview, { reviews: [], loaded: true, error: '' }))
  assert.ok(empty.includes('Your review activity will appear here.'))
})
test('all four pages use real navigation and the current page is marked active', () => {
  for (const page of ['/', '/repositories', '/reviews', '/settings']) {
    const html = render(page, 'Page content')
    assert.ok(html.includes(`aria-current="page" class="nav-item active" href="${page}"`))
    for (const target of ['/', '/repositories', '/reviews', '/settings']) assert.ok(html.includes(`href="${target}"`))
    assert.ok(html.includes('Skip to content'))
  }
})
test('review rows contain collapsed review and finding details with backend metadata', () => {
  const html = renderToStaticMarkup(React.createElement(inbox.ReviewInbox, { reviews: [{ ...review, pullRequestNumber: 7, commit_sha: 'abcdef1', findings: [{ id: 'f1', severity: 'High', title: 'Validate input', file_path: 'app.ts', start_line: 5, end_line: 8, explanation: 'Check the caller input.', recommended_action: 'Reject invalid input.' }] }] }))
  assert.match(html, /<details class="review-detail" id="review-[^"]+">/)
  assert.ok(html.includes('<details class="finding-card">'))
  assert.ok(html.includes('severity-high'))
  assert.ok(html.includes('app.ts:5–8'))
  assert.ok(!html.includes('<details open'))
})

// Optional isolated visual preview. This never runs in the production app.
if (process.env.REVIEWPILOT_VISUAL_PREVIEW) {
  const dir = process.env.REVIEWPILOT_VISUAL_PREVIEW
  mkdirSync(dir, { recursive: true })
  const { ReviewHistory } = load('ReviewHistory', { './ReviewInbox': inbox })
  const history = React.createElement(ReviewHistory, { api: async () => ({ reviews: [] }), getToken: async () => null, refreshKey: 'preview' })
  const overview = React.createElement(Overview, { monitored: 0, reviews: [], loaded: true, loading: false, error: '', connection: React.createElement('section', { className: 'connection-card' }, React.createElement('div', { className: 'connection-header' }, React.createElement('h2', {}, 'GitHub connection'), React.createElement('span', { className: 'status-pill pending' }, 'Not connected')), React.createElement('div', { className: 'connection-body' }, React.createElement('p', {}, 'Connect your GitHub account to get started.'), React.createElement('button', { className: 'primary-btn' }, 'Connect GitHub'))), repositories: React.createElement('section', { className: 'panel' }, React.createElement('div', { className: 'section-heading' }, React.createElement('h2', {}, 'Monitored repositories')), React.createElement('div', { className: 'empty-state' }, React.createElement('h3', {}, 'Your next review starts here'), React.createElement('p', {}, 'Select repositories to start monitoring pull requests.'))) })
  const sampleReview = { ...review, pullRequestNumber: 7, commit_sha: 'abcdef1234567890', summary: 'This test fixture demonstrates how long AI explanations are presented. The review and each finding expand independently.', findings: [{ id: 'f1', severity: 'High', file_path: 'src/handlers/review.ts', start_line: 5, end_line: 8, title: 'Validate request input before processing', explanation: 'The request value is passed through without validation. Check the expected shape before starting processing and return a useful error for invalid requests.', recommended_action: 'Validate the request payload and handle invalid values before creating the review job.' }] }
  const isHistory = process.env.REVIEWPILOT_VISUAL_VIEW === 'history'
  const isReviews = process.env.REVIEWPILOT_VISUAL_VIEW === 'reviews'
  const child = isHistory ? history : isReviews ? React.createElement(inbox.ReviewInbox, { reviews: [sampleReview, { ...sampleReview, id: 'failed', status: 'Failed', error_message: 'Processing unavailable. Please retry the review.' }, { ...sampleReview, id: 'unverified', analysis_verified: false }] }) : overview
  writeFileSync(`${dir}/index.html`, `<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><style>${readFileSync(new URL('../src/styles.css', import.meta.url), 'utf8')}</style></head><body>${render(isReviews || isHistory ? '/reviews' : '/', child)}</body></html>`)
}
