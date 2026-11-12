import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import vm from 'node:vm'
import ts from 'typescript'

const file = readFileSync(new URL('../src/MonitoringPolicy.tsx', import.meta.url), 'utf8')
const source = ts.transpileModule(file.replace(/^import .*\n/, '').replaceAll('export function ', 'function '), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.React },
}).outputText

const current = { enabled: true, branches: ['release/*'], languages: ['Python'], version: 'first' }
const nextTick = () => new Promise(resolve => setImmediate(resolve))
const responseError = (message, status) => Object.assign(new Error(message), { status })

function editor(api) {
  const states = []
  let index, dependencies, pending, cleanup
  const env = vm.createContext({
    AbortController, useId: () => 'policy-explanation',
    useState(initial) {
      const position = index++
      if (!(position in states)) states[position] = initial
      return [states[position], value => { states[position] = typeof value === 'function' ? value(states[position]) : value }]
    },
    useEffect(callback, next) {
      if (!dependencies || next.some((value, offset) => value !== dependencies[offset])) {
        dependencies = next
        pending = callback
      }
    },
    React: { createElement: (type, props, ...children) => ({ type, props: props ?? {}, children }) },
  })
  vm.runInContext(source, env)
  const getToken = async () => 'signed-in'
  function render() {
    index = 0
    const result = env.PolicyEditor({ id: 10, api, getToken })
    if (pending) {
      cleanup?.()
      cleanup = pending()
      pending = null
    }
    return result
  }
  return { render, settle: async () => { await nextTick(); return render() } }
}

function nodes(tree) {
  if (Array.isArray(tree)) return tree.flatMap(nodes)
  if (!tree || typeof tree !== 'object') return []
  return [tree, ...tree.children.flatMap(nodes)]
}
function text(tree) {
  if (Array.isArray(tree)) return tree.map(text).join(' ')
  if (tree && typeof tree === 'object') return text(tree.children)
  return typeof tree === 'string' ? tree : ''
}
const node = (tree, type) => nodes(tree).find(value => value.type === type)
const submit = tree => node(tree, 'form').props.onSubmit({ preventDefault() {} })
const input = (tree, value) => node(tree, 'textarea').props.onChange({ target: { value } })

test('T044 T049 T050: loads saved values and labels native keyboard controls', async () => {
  const app = editor(async (token, path) => {
    assert.equal(await token(), 'signed-in')
    assert.equal(path, '/api/repositories/10/monitoring-policy')
    return current
  })
  assert.match(text(app.render()), /Loading monitoring settings/)
  const tree = await app.settle()
  assert.equal(node(tree, 'textarea').props.value, 'release/*')
  const checkbox = nodes(tree).find(n => n.type === 'label' && text(n).trim() === 'Python')
  assert.equal(node(checkbox, 'input').props.checked, true)
  assert.match(text(tree), /target branch is allowed.*at least one changed source file/)
  assert.match(text(tree), /can still include files in other languages/)
  assert.equal(node(tree, 'form').props['aria-describedby'], 'policy-explanation')
  assert.equal(node(tree, 'button').props.type, 'submit')
})

test('T045: saves with the version precondition and displays confirmation', async () => {
  let finish
  let submitted
  const app = editor(async (_token, _path, options) => {
    if (options.method !== 'PUT') return current
    submitted = JSON.parse(options.body)
    return new Promise(resolve => { finish = resolve })
  })
  app.render()
  input(await app.settle(), 'main\nrelease/*')
  const saving = submit(app.render())
  assert.deepEqual(submitted, { ...current, branches: ['main', 'release/*'] })
  assert.equal(node(app.render(), 'fieldset').props.disabled, true)
  finish({ ...submitted, version: 'second' })
  await saving
  assert.match(text(app.render()), /Monitoring settings saved/)
})

test('T046: invalid rules and empty language selection do not submit', async () => {
  const app = editor(async (_token, _path, options) => {
    assert.notEqual(options.method, 'PUT')
    return current
  })
  app.render()
  input(await app.settle(), 'bad**')
  await submit(app.render())
  assert.match(text(app.render()), /unique Git branch names/)
  input(app.render(), 'main')
  nodes(app.render()).find(n => n.type === 'label' && text(n).trim() === 'Python')
    .children[0].props.onChange({ target: { checked: false } })
  await submit(app.render())
  assert.match(text(app.render()), /Select at least one language/)
})

test('T047: a denied read leaves no editor available', async () => {
  const app = editor(async () => { throw responseError('Check your GitHub access.', 404) })
  app.render()
  const tree = await app.settle()
  assert.equal(node(tree, 'form'), undefined)
  assert.match(text(tree), /Check your GitHub access/)
})

test('T048: a stale save keeps the draft, prevents overwrite, and can reload', async () => {
  let reads = 0
  const app = editor(async (_token, _path, options) => {
    if (options.method === 'PUT') throw responseError('Monitoring settings changed.', 409)
    return ++reads === 1 ? current : { ...current, branches: ['develop'], version: 'other' }
  })
  app.render()
  input(await app.settle(), 'main')
  await submit(app.render())
  const tree = app.render()
  assert.match(text(tree), /Monitoring settings changed/)
  assert.equal(node(tree, 'textarea').props.value, 'main')
  assert.equal(node(tree, 'fieldset').props.disabled, true)
  node(tree, 'button').props.onClick()
  app.render()
  assert.equal(node(await app.settle(), 'textarea').props.value, 'develop')
})
