import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'
import ts from 'typescript'

const source = readFileSync(new URL('../src/NotificationSettings.tsx', import.meta.url), 'utf8')
const code = ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.React },
}).outputText

function mount(api) {
  const values = []
  let cursor = 0
  let effect
  let deps
  const hooks = {
    useState(initial) {
      const i = cursor++
      if (!(i in values)) values[i] = initial
      return [values[i], next => { values[i] = typeof next === 'function' ? next(values[i]) : next }]
    },
    useRef(initial) {
      const i = cursor++
      return values[i] ??= { current: initial }
    },
    useEffect(fn, next) {
      if (!deps || deps.some((value, i) => value !== next[i])) { deps = next; effect = fn }
    },
  }
  const context = vm.createContext({
    exports: {}, require: () => hooks, AbortController, Error,
    React: { createElement: (type, props, ...children) => ({ type, props, children }) },
  })
  vm.runInContext(code, context)
  const props = { api, getToken: async () => 'clerk-session', verifiedEmail: 'verified@example.test' }
  function render() {
    cursor = 0
    const tree = context.exports.NotificationSettings(props)
    if (effect) { const run = effect; effect = undefined; run() }
    return tree
  }
  return { render, async settle() { await new Promise(resolve => setImmediate(resolve)); return render() } }
}

const nodes = node => Array.isArray(node) ? node.flatMap(nodes)
  : node && typeof node === 'object' ? [node, ...node.children.flatMap(nodes)] : []
const text = node => Array.isArray(node) ? node.map(text).join('')
  : node && typeof node === 'object' ? text(node.children) : typeof node === 'string' ? node : ''
const find = (tree, type) => nodes(tree).find(node => node.type === type)
const prefs = { enabled: true, completed: true, partial: false, failed: true, revision: 3,
  updated_at: '2026-11-13T01:00:00Z', delivery: 'unavailable' }

test('REQ-011 loads preferences with labeled native controls and disabled provider status', async () => {
  const app = mount(async (token, path) => {
    assert.equal(await token(), 'clerk-session')
    assert.equal(path, '/api/notification-preferences')
    return prefs
  })
  assert.match(text(app.render()), /Loading email preferences/)
  const tree = await app.settle()
  const labels = nodes(tree).filter(node => node.type === 'label')
  assert.deepEqual(labels.map(text), [' Enable email notifications', ' Review completed',
    ' Review partially completed', ' Review failed'])
  assert.deepEqual(labels.map(label => find(label, 'input').props.checked), [true, true, false, true])
  assert.match(text(tree), /Email delivery is currently unavailable/)
  assert.match(text(tree), /verified@example.test/)
})

test('REQ-011 saves with the loaded revision and retains the draft on conflict', async () => {
  let revision = 3
  const updates = []
  const app = mount(async (_token, _path, request) => {
    if (!request.method) return { ...prefs, revision, failed: revision === 3 }
    const data = JSON.parse(request.body)
    updates.push(data)
    if (data.revision === 3) throw Object.assign(new Error('Changed in another session.'), { status: 409 })
    return { ...prefs, ...data, revision: 5 }
  })
  app.render()
  let tree = await app.settle()
  const change = nodes(tree).filter(node => node.type === 'input')[2]
  change.props.onChange({ target: { checked: true } })
  tree = app.render()
  find(tree, 'form').props.onSubmit({ preventDefault() {} })
  tree = await app.settle()
  assert.equal(updates[0].revision, 3)
  assert.match(text(tree), /Changed in another session/)
  assert.equal(nodes(tree).filter(node => node.type === 'input')[2].props.checked, true)
  assert.equal(nodes(tree).find(node => node.props?.type === 'submit').props.disabled, true)
  revision = 4
  find(tree, 'button').props.onClick()
  app.render()
  tree = await app.settle()
  find(tree, 'form').props.onSubmit({ preventDefault() {} })
  tree = await app.settle()
  assert.deepEqual(updates[1], { enabled: true, completed: true, partial: true, failed: false, revision: 4 })
  assert.match(text(tree), /Email preferences saved/)
})
