import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'
import ts from 'typescript'

const file = readFileSync(new URL('../src/Governance.tsx', import.meta.url), 'utf8')
const { outputText } = ts.transpileModule(file.replace(/^import .*\n/, '').replace('export function ', 'function '), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.React },
})
const tick = () => new Promise(resolve => setImmediate(resolve))
const repo = { id: 10, full_name: 'owner/repo' }

function mount(component, api) {
  const states = []
  let index
  let pending
  let initialized = false
  const env = vm.createContext({
    AbortController,
    useState(initial) {
      const position = index++
      if (!(position in states)) states[position] = initial
      return [states[position], value => { states[position] = value }]
    },
    useEffect(callback) {
      if (!initialized) {
        initialized = true
        pending = callback
      }
    },
    React: { createElement: (type, props, ...children) => ({ type, props: props ?? {}, children }) },
  })
  vm.runInContext(outputText, env)
  return () => {
    index = 0
    const tree = env[component]({ repo, repositories: [repo], api, getToken: async () => 'synthetic' })
    pending?.()
    pending = undefined
    return tree
  }
}

function nodes(tree) {
  if (Array.isArray(tree)) return tree.flatMap(nodes)
  if (!tree || typeof tree !== 'object') return []
  return [tree, ...tree.children.flatMap(nodes)]
}
function wording(tree) {
  if (Array.isArray(tree)) return tree.map(wording).join('')
  if (tree && typeof tree === 'object') return wording(tree.children)
  return typeof tree === 'string' || typeof tree === 'number' ? String(tree) : ''
}

test('governance stays hidden without the server capability', async () => {
  const render = mount('Governance', async (_, path) => {
    assert.equal(path, '/api/governance/access')
    return { repository_governance: false }
  })
  assert.equal(render(), null)
  await tick()
  assert.equal(render(), null)
})

test('policy, audit and preview use repository scope and accessible controls', async () => {
  const requests = []
  const render = mount('RepositoryGovernance', async (_, path, init) => {
    requests.push([path, init?.method ?? 'GET'])
    if (path.endsWith('/retention')) {
      return { status: 'active', automatic_execution: false,
        policy: { version: 2, duration_days: 20, effective_at: '2030-01-01' } }
    }
    if (path.endsWith('/audit-events')) {
      return { events: [{ id: '1', created_at: '2030-01-02', action: 'branch_policy_changed', outcome: 'succeeded' }] }
    }
    return { pull_request_number: 21, record_counts: { review_versions: 2 }, eligibility: 'on_hold',
      retained: ['Security audit events'], external: ['Downloaded exports'] }
  })
  assert.match(wording(render()), /Loading governance information/)
  await tick()
  let tree = render()
  assert.match(wording(tree), /Version 2 retains attempts for 20 days/)
  assert.match(wording(tree), /branch policy changed/)
  assert.ok(nodes(tree).some(node => node.type === 'time' && node.props.dateTime === '2030-01-02'))
  const input = nodes(tree).find(node => node.type === 'input' && node.props.id === 'governance-pr')
  assert.ok(nodes(tree).some(node => node.type === 'label' && node.props.htmlFor === input.props.id))
  input.props.onChange({ target: { value: '21' } })
  tree = render()
  await nodes(tree).find(node => node.type === 'form').props.onSubmit({ preventDefault() {} })
  tree = render()
  const announcement = nodes(tree).find(node => node.props.role === 'status')
  assert.match(wording(announcement), /Pull request #21: on hold/)
  assert.match(wording(announcement), /review versions: 2/)
  assert.deepEqual(requests, [
    ['/api/governance/repositories/10/retention', 'GET'],
    ['/api/governance/repositories/10/audit-events', 'GET'],
    ['/api/governance/repositories/10/pull-requests/21/deletion-preview', 'GET'],
  ])
})
