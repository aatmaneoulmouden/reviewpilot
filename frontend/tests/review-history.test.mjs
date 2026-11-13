import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'
import ts from 'typescript'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

function load(name, ReactRuntime, hooks, globals = {}, modules = {}) {
  const source = readFileSync(new URL(`../src/${name}.tsx`, import.meta.url), 'utf8')
  const code = ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.React },
  }).outputText
  const runtime = vm.createContext({
    React: ReactRuntime, exports: {}, require: name => name === 'react' ? hooks : modules[name],
    URLSearchParams, AbortController, AbortSignal, Date, Blob, Error, TypeError,
    setTimeout: () => 0, clearTimeout() {}, ...globals,
  })
  vm.runInContext(code, runtime)
  return runtime.exports
}

const htmlInbox = load('ReviewInbox', React, React)
const htmlHistory = load('ReviewHistory', React, React, {}, { './ReviewInbox': htmlInbox })
const date = '2026-11-12T12:00:00Z'
const current = {
  id: '11111111-1111-4111-8111-111111111111', title: 'Current report', repository: 'owner/project',
  repository_id: 'repository', pull_request_number: 17, created_at: date, status: 'Completed',
  commit_sha: 'a'.repeat(40), base_sha: 'b'.repeat(40), version: { id: 'current-version', state: 'current', created_at: date },
}
const prior = {
  ...current, id: '22222222-2222-4222-8222-222222222222', title: 'Earlier report', status: 'Partial',
  commit_sha: 'c'.repeat(40), version: { id: 'earlier-version', state: 'superseded', created_at: date },
}
const finding = {
  id: 'finding-1', title: 'Review original finding', category: 'Correctness', severity: 'High',
  explanation: 'Original explanation.', evidence: 'Original evidence.', recommended_action: 'Inspect the result.',
  disposition: 'open', decision_revision: 0,
}

function harness() {
  const ReactRuntime = { Fragment: Symbol('fragment'), createElement: (type, props, ...children) => ({ type, props, children }) }
  let instance
  const hooks = {
    useRef(initial) {
      const index = instance.cursor++
      return instance.state[index] ??= { current: initial }
    },
    useState(initial) {
      const { state, cursor } = instance
      instance.cursor++
      if (!(cursor in state)) state[cursor] = initial
      return [state[cursor], update => { state[cursor] = typeof update === 'function' ? update(state[cursor]) : update }]
    },
    useEffect(run, dependencies) {
      const index = instance.cursor++
      const prior = instance.effects[index]
      if (prior?.dependencies.every((value, i) => Object.is(value, dependencies[i]))) return
      const next = { run, dependencies, cleanup: prior?.cleanup }
      instance.effects[index] = next
      instance.queue.push(next)
    },
  }
  function mount(Component, props) {
    const entry = { cursor: 0, state: [], effects: [], queue: [] }
    const render = () => {
      instance = entry
      entry.cursor = 0
      const tree = Component(props)
      for (const effect of entry.queue.splice(0)) {
        effect.cleanup?.()
        effect.cleanup = effect.run()
      }
      return tree
    }
    return { render, async settle() { render(); await new Promise(resolve => setImmediate(resolve)); return render() } }
  }
  return { ReactRuntime, hooks, mount }
}
const flatten = node => !node || typeof node !== 'object' ? [] :
  Array.isArray(node) ? node.flatMap(flatten) : [node, ...node.children.flatMap(flatten)]
const find = (node, predicate) => flatten(node).find(predicate)
const words = node => Array.isArray(node) ? node.map(words).join(' ') :
  typeof node === 'object' && node ? words(node.children) : typeof node === 'string' ? node : ''
const button = (node, label) => find(node, item => item.type === 'button' && words(item).includes(label))

test('T044 and T053: version rows show distinct snapshot labels and semantic controls', () => {
  const html = renderToStaticMarkup(React.createElement(htmlHistory.HistoryRows, { rows: [current, prior] }))
  assert.match(html, /Current version.*Superseded version/)
  assert.match(html, /Earlier report · owner\/project #17/)
  assert.match(html, /<button[^>]*type="button"/)
  assert.match(html, /<time dateTime=/i)
})

test('T045 and T046: search sends bounded filters and traverses cursor pages', async () => {
  const { ReactRuntime, hooks, mount } = harness()
  const { ReviewHistory } = load('ReviewHistory', ReactRuntime, hooks, {
    FormData: class { constructor(input) { return input } },
  }, { './ReviewInbox': htmlInbox })
  const paths = []
  const component = mount(ReviewHistory, { getToken: async () => 'test', refreshKey: 'active',
    api: async (_, path) => {
      paths.push(path)
      const cursor = new URLSearchParams(path.split('?')[1]).get('cursor')
      return { reviews: cursor ? [prior] : [current], next_cursor: cursor ? null : 'cursor+one',
        repositories: [{ id: 'repository', name: 'owner/project' }] }
    },
  })
  let tree = await component.settle()
  assert.match(paths.at(-1), /view=history&limit=20/)
  assert.equal(button(tree, 'Previous page').props.disabled, true)
  button(tree, 'Next page').props.onClick()
  tree = await component.settle()
  assert.match(paths.at(-1), /cursor=cursor%2Bone/)
  assert.equal(button(tree, 'Next page').props.disabled, true)
  button(tree, 'Previous page').props.onClick()
  tree = await component.settle()
  assert.doesNotMatch(paths.at(-1), /cursor=/)
  find(tree, node => node.type === 'form').props.onSubmit({
    preventDefault() {}, currentTarget: [['q', ' #17 '], ['repository_id', 'repository'], ['status', 'Partial'], ['severity', '']],
  })
  tree = await component.settle()
  const params = new URLSearchParams(paths.at(-1).split('?')[1])
  assert.equal(params.get('q'), '#17')
  assert.equal(params.get('repository_id'), 'repository')
  assert.equal(params.get('status'), 'Partial')
  assert.equal(params.has('severity'), false)
  assert.equal(button(tree, 'Previous page').props.disabled, true)
})

test('T044 and T052: selecting an older attempt fetches and downloads that exact report', async () => {
  const { ReactRuntime, hooks, mount } = harness()
  const calls = []
  const downloads = []
  const revoked = []
  let blob
  const { ReviewHistory } = load('ReviewHistory', ReactRuntime, hooks, {
    URL: { createObjectURL: value => { blob = value; return 'blob:test' }, revokeObjectURL: url => revoked.push(url) },
    document: { body: { append() {} }, createElement: () => ({
      click() { downloads.push([this.href, this.download]) }, remove() {},
    }) },
    setTimeout: (run, delay) => { if (delay === 1000) run(); return 0 },
  }, { './ReviewInbox': htmlInbox })
  const app = mount(ReviewHistory, { getToken: async () => 'test', refreshKey: 'active',
    api: async (getToken, path) => {
      assert.equal(await getToken(), 'test')
      calls.push(path)
      if (path.includes('?view=')) return { reviews: [current], next_cursor: null }
      if (path.endsWith('/versions')) return { reviews: [current, prior], next_cursor: null }
      if (path.endsWith('/export')) return { id: prior.id, commit_sha: prior.commit_sha, version: prior.version }
      return { ...(path.endsWith(prior.id) ? prior : current), analysis_verified: true, findings: [] }
    },
  })
  let root = await app.settle()
  find(root, node => node.type?.name === 'HistoryRows').props.onSelect(current.id)
  root = app.render()
  let detail = find(root, node => node.type?.name === 'SelectedReport')
  let detailApp = mount(detail.type, detail.props)
  const detailTree = await detailApp.settle()
  const related = find(detailTree, node => node.type?.name === 'RelatedAttempts')
  const versions = mount(related.type, related.props)
  const closed = versions.render()
  button(closed, 'View versions and attempts').props.onClick()
  const expanded = await versions.settle()
  assert.ok(calls.includes(`/api/reviews/${current.id}/versions`))
  const oldGroup = flatten(expanded).find(node => node.type?.name === 'HistoryRows' && node.props.rows[0].id === prior.id)
  oldGroup.props.onSelect(prior.id)
  detail = find(app.render(), node => node.type?.name === 'SelectedReport')
  detailApp = mount(detail.type, detail.props)
  const previousReport = await detailApp.settle()
  button(previousReport, 'Download report JSON').props.onClick()
  await detailApp.settle()
  assert.ok(calls.includes(`/api/reviews/${prior.id}/export`))
  assert.deepEqual(downloads, [['blob:test', `review-${prior.id}.json`]])
  assert.deepEqual(revoked, ['blob:test'])
  assert.equal(JSON.parse(await blob.text()).commit_sha, prior.commit_sha)
})

function decisionForm(controls) {
  const { ReactRuntime, hooks, mount } = harness()
  const { ReviewInbox } = load('ReviewInbox', ReactRuntime, hooks, { crypto: { randomUUID: () => 'request-key' } })
  const tree = ReviewInbox({ reviews: [{ ...current, pullRequestNumber: 17, analysis_verified: true,
    findings: [finding] }], decisions: controls })
  const card = find(tree, node => node.type?.name === 'FindingCard')
  const decision = find(card.type(card.props), node => node.type?.name === 'FindingDisposition')
  return mount(decision.type, decision.props)
}
const selectAction = (form, action) => find(form.render(), node => node.type === 'select')
  .props.onChange({ target: { value: action } })
const typeReason = (form, reason) => find(form.render(), node => node.type === 'textarea')
  .props.onChange({ target: { value: reason } })
const submit = form => find(form.render(), node => node.type === 'form').props.onSubmit({ preventDefault() {} })

test('T047 through T049: acknowledges and validates dismissal and escalation explanations', async () => {
  const calls = []
  const form = decisionForm({
    load: async () => { throw Error('Unexpected history request') },
    save: async (_, input) => {
      calls.push(input)
      return { revision: calls.length, disposition: input.action === 'acknowledge' ? 'acknowledged' : 'escalated' }
    },
  })
  selectAction(form, 'acknowledge')
  submit(form)
  await form.settle()
  assert.equal(calls[0].expected_revision, 0)
  assert.match(words(form.render()), /Acknowledged.*Decision saved/)
  selectAction(form, 'dismiss')
  assert.equal(find(form.render(), node => node.type === 'textarea').props.required, true)
  typeReason(form, 'short')
  assert.equal(button(form.render(), 'Save decision').props.disabled, true)
  selectAction(form, 'escalate')
  typeReason(form, 'Please review these assumptions.')
  assert.equal(button(form.render(), 'Save decision').props.disabled, false)
  submit(form)
  await form.settle()
  assert.equal(calls[1].expected_revision, 1)
  assert.equal(calls[1].action, 'escalate')
  assert.match(words(form.render()), /Escalated.*Decision saved/)
})

test('T050, T051, T054: a conflict refreshes state and preserves explanation; history escapes text', async () => {
  const malicious = '<img src=x onerror=alert(1)>'
  const entry = { id: 'decision', actor_id: 'reviewer-42', created_at: date, action: 'acknowledge',
    previous: 'open', disposition: 'acknowledged', rationale: malicious, revision: 1 }
  const form = decisionForm({
    load: async () => ({ disposition: 'acknowledged', revision: 1, events: [entry], next_before: null }),
    save: async () => { throw Object.assign(new Error('Conflict'), { status: 409 }) },
  })
  selectAction(form, 'dismiss')
  typeReason(form, 'There is a guard at the call site.')
  submit(form)
  await form.settle()
  const tree = form.render()
  assert.equal(find(tree, node => node.type === 'textarea').props.value, 'There is a guard at the call site.')
  assert.match(words(find(tree, node => node.props?.role === 'alert')), /latest status.*explanation is still here/)
  const history = find(tree, node => node.type?.name === 'DecisionHistory')
  const html = renderToStaticMarkup(React.createElement(htmlInbox.DecisionHistory, history.props))
  assert.match(html, /Acknowledge.*<time.*reviewer-42.*&lt;img/)
  assert.doesNotMatch(html, /<img/)
})

test('REQ-011 opens a linked attempt directly using the authenticated detail API', async () => {
  const { ReactRuntime, hooks, mount } = harness()
  const { ReviewHistory, reviewFromSearch } = load('ReviewHistory', ReactRuntime, hooks, {}, { './ReviewInbox': htmlInbox })
  const paths = []
  const initialReview = reviewFromSearch(`?review=${prior.id}`)
  assert.equal(initialReview, prior.id)
  assert.equal(reviewFromSearch('?review=https://other.example/'), undefined)
  const component = mount(ReviewHistory, {
    getToken: async () => 'test', refreshKey: 'active', initialReview,
    api: async (getToken, path) => {
      assert.equal(await getToken(), 'test')
      paths.push(path)
      return prior
    },
  })
  const root = await component.settle()
  const detail = find(root, node => node.type?.name === 'SelectedReport')
  assert.equal(detail.props.id, prior.id)
  await mount(detail.type, detail.props).settle()
  assert.deepEqual(paths, [`/api/reviews/${prior.id}`])
})
