import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'
import ts from 'typescript'

const source = readFileSync(new URL('../src/App.tsx', import.meta.url), 'utf8')
const ast = ts.createSourceFile('App.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
const functions = ast.statements.filter(node => ts.isFunctionDeclaration(node)
  && ['apiRequest', 'githubRequest', 'Workspace', 'ConnectedReviewInbox'].includes(node.name?.text)).map(node => node.getText(ast)).join('\n')
const code = ts.transpileModule(functions, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.React },
}).outputText

function workspace(fetch, component = 'Workspace') {
  let timer
  let pathname = '/repositories'
  const states = []
  let cursor = 0
  let effect
  let dependencies
  const icons = Object.fromEntries(['GitPullRequest', 'ShieldCheck', 'Check', 'CheckCircle2', 'Github', 'GitBranch', 'UserButton'].map(name => [name, name]))
  const getToken = async () => 'token'
  const context = vm.createContext({
    ...icons, NotificationSettings: 'NotificationSettings', MonitoringSettings: 'MonitoringSettings', AppLayout: 'AppLayout', Overview: 'Overview', Link: 'a', useLocation: () => ({ pathname }), ConnectedReviewInbox: 'ConnectedReviewInbox', ReviewInbox: 'ReviewInbox', Headers, AbortSignal,
    setTimeout: callback => { timer = callback; return 1 },
    clearTimeout: () => { timer = null },
    fetch: (url, options) => {
      assert.ok([
        '/api/github/connection',
        '/api/github/repositories',
        '/api/repositories/monitored',
        '/api/reviews',
      ].includes(url.split('?')[0]) || /^\/api\/reviews\/[^/]+\/retry$/.test(url), `Unexpected workspace API request: ${url}`)
      return fetch(url, options)
    },
    useUser: () => ({ user: null }),
    useAuth: () => ({ getToken }),
    useState: initial => {
      const index = cursor++
      if (!(index in states)) states[index] = initial
      return [states[index], value => { states[index] = typeof value === 'function' ? value(states[index]) : value }]
    },
    useEffect: (callback, next) => {
      if (!dependencies || next.some((value, index) => value !== dependencies[index])) {
        dependencies = next
        effect = callback
      }
    },
    React: { createElement: (type, props, ...children) => ({ type, props: props ?? {}, children }) },
  })
  vm.runInContext(code, context)
  const render = () => {
    cursor = 0
    const tree = context[component]({ refreshKey: 'test' })
    if (effect) { const callback = effect; effect = null; callback() }
    return tree
  }
  render()
  return { render, navigate: path => { pathname = path; return render() }, poll: () => timer(), settle: async () => { await new Promise(resolve => setImmediate(resolve)); return render() } }
}
const response = (data, ok = true, status = ok ? 200 : 503) => ({ ok, status, json: async () => data })
const connection = { connected: true, health: 'healthy', connection: { github_login: 'dev' } }
const repositories = { repositories: [{ id: 10, full_name: 'team/project', html_url: 'https://github.com/team/project' }], total_count: 1, page: 1, has_more: false }
function nodes(tree) {
  if (!tree || typeof tree !== 'object') return []
  if (Array.isArray(tree)) return tree.flatMap(nodes)
  return [tree, ...tree.children.flatMap(nodes)]
}
function text(tree) {
  if (Array.isArray(tree)) return tree.map(text).join(' ')
  if (tree && typeof tree === 'object') return text(tree.children)
  return typeof tree === 'string' ? tree : ''
}
function button(tree, label) { return nodes(tree).find(node => node.type === 'button' && text(node).includes(label)) }

test('repository failure shows retry instead of empty results, and retry recovers', async () => {
  let fail = true
  const app = workspace(async url => url.endsWith('/connection') ? response(connection)
    : url.includes('/github/repositories') ? response(fail ? { detail: 'GitHub unavailable' } : repositories, !fail)
      : response({ repositories: [] }))
  let tree = await app.settle()
  assert.match(text(tree), /Could not load repositories/)
  assert.doesNotMatch(text(tree), /No accessible repositories/)
  fail = false
  button(tree, 'Retry loading repositories').props.onClick()
  app.render()
  tree = await app.settle()
  assert.match(text(tree), /team\/project/)
  assert.match(text(tree), /No repositories are currently monitored/)
})

test('loading and empty repositories have distinct states', async () => {
  let finish
  const pending = new Promise(resolve => { finish = resolve })
  const app = workspace(async url => url.endsWith('/connection') ? response(connection)
    : url.includes('/github/repositories') ? pending : response({ repositories: [] }))
  assert.match(text(await app.settle()), /Loading accessible repositories/)
  finish(response({ ...repositories, repositories: [], total_count: 0 }))
  assert.match(text(await app.settle()), /No accessible repositories/)
})

test('save progress disables editing; failed save keeps changes and can be retried', async () => {
  let finish
  let fail = true
  const pending = new Promise(resolve => { finish = resolve })
  const app = workspace(async (url, options) => options.method === 'PUT'
    ? fail ? pending : response({ repositories: [{ id: 10 }] })
    : url.endsWith('/connection') ? response(connection)
      : url.includes('/github/repositories') ? response(repositories) : response({ repositories: [] }))
  let tree = await app.settle()
  nodes(tree).find(node => node.type === 'input').props.onChange()
  tree = app.render()
  const saving = button(tree, 'Save monitored repositories').props.onClick()
  tree = app.render()
  assert.match(text(tree), /Saving monitored repositories/)
  assert.equal(nodes(tree).find(node => node.type === 'input').props.disabled, true)
  finish(response({ detail: 'Please retry' }, false, 500))
  await saving
  tree = app.render()
  assert.match(text(tree), /Your changes are kept/)
  assert.equal(nodes(tree).find(node => node.type === 'input').props.checked, true)
  assert.match(text(tree), /Not monitored/)
  fail = false
  await button(tree, 'Retry saving selection').props.onClick()
  tree = app.render()
  assert.match(text(tree), /Monitored repositories saved/)
  assert.match(text(tree), /Currently monitored/)
  assert.equal(button(tree, 'Save monitored repositories').props.disabled, true)
})


test('access failure while saving clears repository data', async () => {
  const app = workspace(async (url, options) => options.method === 'PUT'
    ? response({ detail: 'GitHub access revoked' }, false, 403)
    : url.endsWith('/connection') ? response(connection)
      : url.includes('/github/repositories') ? response(repositories) : response({ repositories: [] }))
  let tree = await app.settle()
  nodes(tree).find(node => node.type === 'input').props.onChange()
  await button(app.render(), 'Save monitored repositories').props.onClick()
  tree = app.render()
  assert.match(text(tree), /GitHub access revoked/)
  assert.doesNotMatch(text(tree), /team\/project/)
})

test('review polling clears reports when access cannot be verified', async () => {
  let fail = false
  const app = workspace(async () => fail ? response({ detail: 'GitHub unavailable' }, false)
    : response({ reviews: [{ id: 'review-1', title: 'Private report', pull_request_number: 1 }] }), 'ConnectedReviewInbox')
  assert.equal((await app.settle()).props.reviews.length, 1)
  fail = true
  app.poll()
  const tree = await app.settle()
  assert.equal(tree.props.reviews.length, 0)
  assert.equal(tree.props.error, 'GitHub unavailable')
})

test('connected inbox sends Clerk auth, maps backend rows, and refreshes statuses', async () => {
  let status = 'Queued'
  const requests = []
  const app = workspace(async (url, options) => {
    requests.push({ url, options })
    return response({ reviews: [{ id: 'review-1', repository: 'team/project', pull_request_number: 42, title: 'Fix bug', status }] })
  }, 'ConnectedReviewInbox')
  let tree = await app.settle()
  assert.equal(requests[0].url, '/api/reviews')
  assert.equal(requests[0].options.headers.get('Authorization'), 'Bearer token')
  assert.equal(tree.props.reviews[0].pullRequestNumber, 42)
  assert.equal(tree.props.reviews[0].status, 'Queued')
  status = 'Completed'
  app.poll()
  tree = await app.settle()
  assert.equal(tree.props.reviews[0].status, 'Completed')
  assert.equal(tree.props.reviews[0].analysis_verified, false)
  assert.deepEqual([...tree.props.reviews[0].findings], [])
})

test('connected inbox distinguishes failed loading from empty data and retries', async () => {
  let fail = true
  const app = workspace(async () => response(fail ? { detail: 'Unavailable' } : { reviews: [] }, !fail), 'ConnectedReviewInbox')
  let tree = await app.settle()
  assert.equal(tree.props.error, 'Unavailable')
  assert.equal(tree.props.loaded, false)
  fail = false
  tree.props.onRefresh()
  app.render()
  tree = await app.settle()
  assert.equal(tree.props.error, '')
  assert.equal(tree.props.loaded, true)
  assert.equal(tree.props.reviews.length, 0)
})


test('dashboard navigation preserves unsaved repository selection', async () => {
  const app = workspace(async url => url.endsWith('/connection') ? response(connection)
    : url.includes('/github/repositories') ? response(repositories) : response({ repositories: [] }))
  let tree = await app.settle()
  nodes(tree).find(node => node.type === 'input').props.onChange()
  app.navigate('/settings')
  tree = app.navigate('/repositories')
  assert.equal(nodes(tree).find(node => node.type === 'input').props.checked, true)
  assert.match(text(tree), /Will monitor/)
  assert.match(text(tree), /unsaved changes/)
})

test('manual retry uses the Clerk session and refreshes the inbox with both attempts', async () => {
  const original = { id: 'review-1', pull_request_number: 42, status: 'Failed' }
  const child = { id: 'review-2', pull_request_number: 42, status: 'Queued', retry_of_review_id: original.id }
  let retries = 0
  const app = workspace(async (url, options) => {
    if (options.method === 'POST') {
      assert.equal(url, '/api/reviews/review-1/retry')
      assert.equal(options.headers.get('Authorization'), 'Bearer token')
      assert.ok(options.signal)
      retries++
      return response({ review_id: child.id, status: child.status }, true, 202)
    }
    return response({ reviews: retries ? [child, original] : [original] })
  }, 'ConnectedReviewInbox')
  const initial = await app.settle()
  const accepted = await initial.props.onRetry(original.id)
  assert.equal(accepted.review_id, child.id)
  assert.equal(app.render().props.reviews[0].id, original.id)
  const refreshed = await app.settle()
  assert.deepEqual(Array.from(refreshed.props.reviews, review => review.id), [child.id, original.id])
  assert.equal(refreshed.props.reviews[0].status, 'Queued')
  assert.equal(retries, 1)
})
