import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { onRequest } from '../functions/api/[[path]].js'

async function withUpstream(handler, run) {
  const original = globalThis.fetch
  globalThis.fetch = handler
  try { await run() } finally { globalThis.fetch = original }
}

test('Pages forwards both dashboard APIs to Render and preserves JSON', async () => {
  const routes = JSON.parse(readFileSync(new URL('../public/_routes.json', import.meta.url)))
  assert.deepEqual(routes, { version: 1, include: ['/api/*'], exclude: [] })
  await withUpstream(async (request, options) => {
    assert.equal(new URL(request.url).origin, 'https://reviewpilot-u1oa.onrender.com')
    assert.equal(request.method, 'GET')
    assert.equal(request.headers.get('Authorization'), 'Bearer test-token')
    assert.equal(request.headers.get('Cookie'), null)
    assert.equal(options.redirect, 'manual')
    return Response.json({ path: new URL(request.url).pathname })
  }, async () => {
    for (const path of ['/api/github/connection', '/api/reviews']) {
      const response = await onRequest({ request: new Request(`https://reviewpilot-16n.pages.dev${path}`, {
        headers: { Authorization: 'Bearer test-token', Cookie: 'test=value' },
      }) })
      assert.equal(response.status, 200)
      assert.match(response.headers.get('Content-Type'), /application\/json/)
      assert.equal(response.headers.get('Cache-Control'), 'no-store')
      assert.deepEqual(await response.json(), { path })
    }
  })
})

test('Pages preserves query parameters, callback POST and selection PUT bodies', async () => {
  await withUpstream(async request => {
    assert.equal(new URL(request.url).search, '?page=2&per_page=30')
    assert.equal(request.headers.get('Content-Type'), 'application/json')
    assert.deepEqual(await request.json(), { test: 'payload' })
    assert.ok(['POST', 'PUT'].includes(request.method))
    return Response.json({ saved: true })
  }, async () => {
    for (const [method, path] of [['POST', '/api/github/callback'], ['PUT', '/api/repositories/monitored']]) {
      const response = await onRequest({ request: new Request(`https://frontend.example${path}?page=2&per_page=30`, {
        method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ test: 'payload' }),
      }) })
      assert.deepEqual(await response.json(), { saved: true })
    }
  })
})

test('Pages retains backend JSON authentication and validation errors', async () => {
  for (const status of [401, 403, 422, 503]) {
    await withUpstream(async () => Response.json({ detail: 'Backend error' }, { status }), async () => {
      const response = await onRequest({ request: new Request('https://frontend.example/api/reviews') })
      assert.equal(response.status, status)
      assert.deepEqual(await response.json(), { detail: 'Backend error' })
    })
  }
})

test('Pages converts upstream HTML, redirects and network failures to sanitized JSON', async () => {
  for (const upstream of [
    () => new Response('<!doctype html><title>Private upstream diagnostics</title>', { headers: { 'Content-Type': 'text/html' } }),
    () => new Response(null, { status: 302, headers: { Location: 'https://untrusted.example', 'Content-Type': 'application/json' } }),
    () => { throw new Error('Private network diagnostics') },
  ]) {
    await withUpstream(upstream, async () => {
      const response = await onRequest({ request: new Request('https://frontend.example/api/reviews') })
      assert.equal(response.status, 502)
      assert.equal(response.headers.get('Cache-Control'), 'no-store')
      assert.equal(response.headers.get('Location'), null)
      assert.deepEqual(await response.json(), { detail: 'The ReviewPilot API is unavailable. Please try again.' })
    })
  }
})
