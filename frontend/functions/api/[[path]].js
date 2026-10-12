// Pages does not use vercel.json. Keep the same-origin API contract here.
const BACKEND_ORIGIN = 'https://reviewpilot-u1oa.onrender.com'

function unavailable() {
  return Response.json({ detail: 'The ReviewPilot API is unavailable. Please try again.' }, {
    status: 502,
    headers: { 'Cache-Control': 'no-store' },
  })
}

export async function onRequest({ request }) {
  const incoming = new URL(request.url)
  const target = new URL(BACKEND_ORIGIN)
  target.pathname = incoming.pathname
  target.search = incoming.search

  const upstreamRequest = new Request(target, request)
  upstreamRequest.headers.delete('Host')
  upstreamRequest.headers.delete('Cookie')

  try {
    // Never follow an upstream redirect with a user's Bearer token.
    const upstream = await fetch(upstreamRequest, { redirect: 'manual' })
    const contentType = upstream.headers.get('Content-Type') || ''
    if (upstream.status >= 300 && upstream.status < 400
      || !/^application\/(?:json|[\w.+-]+\+json)(?:\s*;|$)/i.test(contentType)) {
      return unavailable()
    }
    const response = new Response(upstream.body, upstream)
    response.headers.set('Cache-Control', 'no-store')
    return response
  } catch {
    return unavailable()
  }
}
