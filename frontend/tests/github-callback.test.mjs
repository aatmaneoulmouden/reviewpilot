import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'
import ts from 'typescript'

// Execute the actual callback component with browser/auth boundaries stubbed.
// No Clerk session or GitHub credentials are needed for these redirect tests.
const source = readFileSync(new URL('../src/App.tsx', import.meta.url), 'utf8')
const ast = ts.createSourceFile('App.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
const functions = ast.statements.filter(node => ts.isFunctionDeclaration(node)
  && ['apiRequest', 'githubRequest', 'GitHubCallback'].includes(node.name?.text)).map(node => node.getText(ast)).join('\n')
const code = ts.transpileModule(functions, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.React },
}).outputText

async function runCallback(query, retained = {}, responseOk = true) {
  const storage = new Map(Object.entries({
    'reviewpilot.github.state': 'test-state',
    'reviewpilot.github.authorizationUrl': 'https://github.com/login/oauth/authorize?state=test-state',
    ...retained,
  }))
  const requests = []
  const redirects = []
  const errors = []
  let finished
  const complete = new Promise(resolve => { finished = resolve })
  const context = vm.createContext({
    URL, URLSearchParams, Headers,
    useAuth: () => ({ isLoaded: true, getToken: async () => 'test-clerk-token' }),
    useRef: () => ({ current: false }),
    useState: () => ['', value => { errors.push(value); if (value !== 'Confirming account ownership and saving your connection...') finished() }],
    useEffect: callback => callback(),
    React: { createElement: () => null }, GitPullRequest: () => null,
    sessionStorage: {
      getItem: key => storage.get(key) ?? null,
      setItem: (key, value) => storage.set(key, value),
      removeItem: key => storage.delete(key),
    },
    window: {
      location: { search: query, replace: url => { redirects.push(url); finished() } },
      history: { replaceState: () => {} },
    },
    fetch: async (url, options) => {
      requests.push({ url, options })
      return { ok: responseOk, status: responseOk ? 200 : 400,
        json: async () => responseOk ? { connected: true } : { detail: 'Invalid or expired GitHub callback state' } }
    },
  })
  vm.runInContext(`${code}\nGitHubCallback()`, context)
  await complete
  return { storage, requests, redirects, errors }
}

test('combined installation/OAuth callback sends installation, code, state and Clerk Bearer token', async () => {
  const result = await runCallback('?installation_id=789&code=test-code&state=test-state&setup_action=install')
  assert.equal(result.requests.length, 1)
  const { url, options } = result.requests[0]
  assert.equal(url, '/api/github/callback')
  assert.equal(options.method, 'POST')
  assert.equal(options.headers.get('Authorization'), 'Bearer test-clerk-token')
  assert.equal(options.headers.get('Content-Type'), 'application/json')
  assert.deepEqual(JSON.parse(options.body), { installation_id: 789, code: 'test-code', state: 'test-state', setup_action: 'install' })
  assert.deepEqual(result.redirects, ['/'])
  assert.equal(result.storage.size, 0)
})

test('setup callback retains installation and redirects through OAuth', async () => {
  const result = await runCallback('?installation_id=789&state=test-state&setup_action=update')
  assert.equal(result.requests.length, 0)
  assert.equal(result.storage.get('reviewpilot.github.installationId'), '789')
  assert.equal(result.storage.get('reviewpilot.github.setupAction'), 'update')
  assert.deepEqual(result.redirects, ['https://github.com/login/oauth/authorize?state=test-state'])
})

test('separate OAuth callback uses the retained installation', async () => {
  const result = await runCallback('?code=test-code&state=test-state', {
    'reviewpilot.github.installationId': '789', 'reviewpilot.github.setupAction': 'update',
  })
  assert.deepEqual(JSON.parse(result.requests[0].options.body), {
    installation_id: 789, code: 'test-code', state: 'test-state', setup_action: 'update',
  })
  assert.deepEqual(result.redirects, ['/'])
})

test('wrong state cannot submit a combined callback', async () => {
  const result = await runCallback('?installation_id=789&code=test-code&state=wrong')
  assert.equal(result.requests.length, 0)
  assert.equal(result.storage.size, 0)
  assert.match(result.errors.at(-1), /state is missing or expired/)
})

test('failed backend callback shows error and clears pending flow', async () => {
  const result = await runCallback('?installation_id=789&code=test-code&state=test-state', {}, false)
  assert.deepEqual(result.redirects, [])
  assert.equal(result.storage.size, 0)
  assert.equal(result.errors.at(-1), 'Invalid or expired GitHub callback state')
})

test('monitored repository requests use the repositories API and authenticated replacement payload', async () => {
  const requests = []
  const context = vm.createContext({
    Headers,
    fetch: async (url, options) => {
      requests.push({ url, options })
      return { ok: true, json: async () => ({ repositories: [{ id: 789, full_name: 'team/project' }] }) }
    },
  })
  vm.runInContext(code, context)
  const getToken = async () => 'test-clerk-token'
  const loaded = await context.apiRequest(getToken, '/api/repositories/monitored')
  assert.equal(loaded.repositories[0].id, 789)
  await context.apiRequest(getToken, '/api/repositories/monitored', {
    method: 'PUT', body: JSON.stringify({ repository_ids: [789, 123] }),
  })
  assert.deepEqual(requests.map(request => request.url), [
    '/api/repositories/monitored', '/api/repositories/monitored',
  ])
  assert.equal(requests[1].options.method, 'PUT')
  assert.deepEqual(JSON.parse(requests[1].options.body), { repository_ids: [789, 123] })
  for (const request of requests) {
    assert.equal(request.options.headers.get('Authorization'), 'Bearer test-clerk-token')
  }
  assert.equal(requests[1].options.headers.get('Content-Type'), 'application/json')
})

test('protected repository requests obtain a fresh Clerk Bearer token each time', async () => {
  const requests = []
  let tokenCalls = 0
  const context = vm.createContext({
    Headers,
    fetch: async (url, options) => {
      requests.push({ url, options })
      return { ok: true, json: async () => ({ repositories: [] }) }
    },
  })
  vm.runInContext(code, context)
  const getToken = async () => `clerk-token-${++tokenCalls}`
  await context.githubRequest(getToken, '/repositories?page=1&per_page=30')
  await context.apiRequest(getToken, '/api/repositories/monitored')
  await context.apiRequest(getToken, '/api/repositories/monitored', {
    method: 'PUT', body: JSON.stringify({ repository_ids: [] }),
    headers: { Authorization: 'Bearer stale-token', 'X-Request-ID': 'selection-save' },
  })
  assert.deepEqual(requests.map(({ url }) => url), [
    '/api/github/repositories?page=1&per_page=30',
    '/api/repositories/monitored', '/api/repositories/monitored',
  ])
  assert.deepEqual(requests.map(({ options }) => options.headers.get('Authorization')), [
    'Bearer clerk-token-1', 'Bearer clerk-token-2', 'Bearer clerk-token-3',
  ])
  assert.equal(requests[2].options.headers.get('X-Request-ID'), 'selection-save')
})

test('missing Clerk session blocks protected requests before fetch', async () => {
  let calls = 0
  const context = vm.createContext({ Headers, fetch: async () => { calls++ } })
  vm.runInContext(code, context)
  const getToken = async () => null
  await assert.rejects(context.githubRequest(getToken, '/repositories'), /session has expired/)
  await assert.rejects(context.apiRequest(getToken, '/api/repositories/monitored'), /session has expired/)
  await assert.rejects(context.apiRequest(getToken, '/api/repositories/monitored', {
    method: 'PUT', body: JSON.stringify({ repository_ids: [] }),
  }), /session has expired/)
  assert.equal(calls, 0)
})

test('HTML success responses produce a useful API error without exposing the body', async () => {
  const context = vm.createContext({
    Headers,
    fetch: async () => ({ ok: true, json: async () => { throw new SyntaxError('Private HTML body') } }),
  })
  vm.runInContext(code, context)
  for (const path of ['/api/github/connection', '/api/reviews']) {
    await assert.rejects(context.apiRequest(async () => 'test-token', path),
      /^Error: The ReviewPilot API returned an invalid response\./)
  }
})
