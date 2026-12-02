export interface Env {
  QA_STUDIO_UPDATES: R2Bucket
  ADMIN_TOKEN: string
}

interface FileMeta {
  sha256: string
  size: number
  contentType: string
  uploadedAt: string
}

const FILES_PREFIX = 'files/'
const MAX_BYTES = 95 * 1024 * 1024

const CORS_HEADERS = {
  'access-control-allow-origin': '*',
  'access-control-allow-methods': 'GET, HEAD, OPTIONS',
  'access-control-allow-headers': 'content-type, authorization, x-admin-token',
}

function jsonResponse(data: unknown, status = 200, extraHeaders: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(data, null, 2), {
    status,
    headers: {
      'content-type': 'application/json; charset=utf-8',
      ...CORS_HEADERS,
      ...extraHeaders,
    },
  })
}

function contentTypeFor(name: string): string {
  if (name.endsWith('.json')) return 'application/json; charset=utf-8'
  if (name.endsWith('.deb')) return 'application/vnd.debian.binary-package'
  if (name.endsWith('.AppImage')) return 'application/x-executable'
  if (name.endsWith('.tar.gz')) return 'application/gzip'
  if (name.endsWith('.zip')) return 'application/zip'
  return 'application/octet-stream'
}

function cacheControlFor(name: string): string {
  if (name === 'latest.json' || name.endsWith('.json') || name.endsWith('.sig')) {
    return 'no-cache, no-store, must-revalidate'
  }
  return 'public, max-age=3600, immutable'
}

async function timingSafeEqual(a: string, b: string): Promise<boolean> {
  const enc = new TextEncoder()
  const ab = enc.encode(a)
  const bb = enc.encode(b)
  if (ab.byteLength !== bb.byteLength) return false
  const [x, y] = await Promise.all([
    crypto.subtle.digest('SHA-256', ab),
    crypto.subtle.digest('SHA-256', bb),
  ])
  const xb = new Uint8Array(x)
  const yb = new Uint8Array(y)
  let diff = 0
  for (let i = 0; i < xb.length; i++) diff |= xb[i] ^ yb[i]
  return diff === 0
}

async function authorized(request: Request, env: Env): Promise<boolean> {
  const header = request.headers.get('authorization') ?? request.headers.get('x-admin-token') ?? ''
  const token = header.replace(/^Bearer\s+/i, '').trim()
  if (!token || !env.ADMIN_TOKEN) return false
  return timingSafeEqual(token, env.ADMIN_TOKEN)
}

function validArtifactName(name: string): string | null {
  const safeName = name.replace(/[^a-zA-Z0-9._-]/g, '')
  if (!safeName || safeName !== name || safeName.includes('..')) {
    return null
  }
  return safeName
}

async function handleUpload(name: string, request: Request, env: Env): Promise<Response> {
  const safeName = validArtifactName(name)
  if (!safeName) {
    return jsonResponse({ error: 'invalid file name' }, 400)
  }

  const length = Number(request.headers.get('content-length') ?? '0')
  if (length > MAX_BYTES) {
    return jsonResponse({ error: `file exceeds limit (${MAX_BYTES} bytes)` }, 413)
  }

  const buf = await request.arrayBuffer()
  if (buf.byteLength > MAX_BYTES) {
    return jsonResponse({ error: `file exceeds limit (${MAX_BYTES} bytes)` }, 413)
  }

  const digest = await crypto.subtle.digest('SHA-256', buf)
  const sha256 = [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('')

  const meta: FileMeta = {
    sha256,
    size: buf.byteLength,
    contentType: contentTypeFor(safeName),
    uploadedAt: new Date().toISOString(),
  }

  await env.QA_STUDIO_UPDATES.put(FILES_PREFIX + safeName, buf, {
    httpMetadata: { contentType: meta.contentType },
    customMetadata: { sha256, size: String(meta.size), uploadedAt: meta.uploadedAt },
  })

  return jsonResponse({
    ok: true,
    name: safeName,
    size: buf.byteLength,
    sha256,
    uploadedAt: meta.uploadedAt,
  })
}

async function handleDelete(name: string, env: Env): Promise<Response> {
  const safeName = validArtifactName(name)
  if (!safeName) {
    return jsonResponse({ error: 'invalid file name' }, 400)
  }
  await env.QA_STUDIO_UPDATES.delete(FILES_PREFIX + safeName)
  return jsonResponse({ ok: true, deleted: safeName })
}

async function handleDownload(name: string, env: Env, request: Request): Promise<Response> {
  const safeName = validArtifactName(name)
  if (!safeName) {
    return new Response('Not found', { status: 404 })
  }
  const key = FILES_PREFIX + safeName

  if (request.method === 'HEAD') {
    const obj = await env.QA_STUDIO_UPDATES.head(key)
    if (obj === null) return new Response('Not found', { status: 404 })
    const headers = new Headers({
      'content-type': obj.httpMetadata?.contentType ?? contentTypeFor(safeName),
      'content-length': String(obj.size),
      'cache-control': cacheControlFor(safeName),
      ...CORS_HEADERS,
    })
    const sha = obj.customMetadata?.sha256
    if (sha) {
      headers.set('etag', `"${sha}"`)
      headers.set('x-checksum-sha256', sha)
    }
    return new Response(null, { status: 200, headers })
  }

  const obj = await env.QA_STUDIO_UPDATES.get(key)
  if (obj === null) return new Response('Not found', { status: 404 })

  const headers = new Headers({
    'content-type': obj.httpMetadata?.contentType ?? contentTypeFor(safeName),
    'content-length': String(obj.size),
    'cache-control': cacheControlFor(safeName),
    ...CORS_HEADERS,
  })
  const sha = obj.customMetadata?.sha256
  if (sha) {
    headers.set('etag', `"${sha}"`)
    headers.set('x-checksum-sha256', sha)
  }

  const bytes = await obj.arrayBuffer()
  return new Response(bytes as ArrayBuffer, { headers })
}

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

async function handleIndex(env: Env, request: Request): Promise<Response> {
  const base = new URL(request.url).origin
  const list = await env.QA_STUDIO_UPDATES.list({
    prefix: FILES_PREFIX,
    include: ['customMetadata'],
  })
  const items = list.objects
    .map((o) => ({
      name: o.key.slice(FILES_PREFIX.length),
      size: o.size,
      sha256: o.customMetadata?.sha256 ?? '',
    }))
    .filter((item) => item.name.length > 0)
    .sort((a, b) => a.name.localeCompare(b.name))

  const rows = items
    .map((item) => {
      const kb = (item.size / 1024).toFixed(1)
      const shortSha = item.sha256 ? item.sha256.slice(0, 16) + '…' : '—'
      return `<tr>
        <td><a href="${base}/${encodeURIComponent(item.name)}">${escapeHtml(item.name)}</a></td>
        <td>${kb} KB</td>
        <td><code>${escapeHtml(shortSha)}</code></td>
      </tr>`
    })
    .join('\n')

  const html = `<!doctype html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <title>QA Studio — Servidor de Actualizaciones</title>
  <style>
    body { font-family: system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif; max-width: 780px; margin: 40px auto; padding: 0 20px; line-height: 1.5; color: #16212b; background: #f4f6f9; }
    main { background: #ffffff; border: 1px solid #d3dce5; border-radius: 8px; padding: 24px; }
    h1 { font-size: 22px; margin-top: 0; color: #0b5f9e; }
    code { background: #edf1f5; padding: 2px 6px; border-radius: 4px; font-family: ui-monospace, monospace; font-size: 0.9em; }
    table { width: 100%; border-collapse: collapse; margin-top: 12px; }
    th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid #edf1f5; font-size: 14px; }
    a { color: #0b5f9e; text-decoration: none; font-weight: 500; }
    a:hover { text-decoration: underline; }
  </style>
</head>
<body>
  <main>
    <h1>QA Studio — Servidor de Distribución de Actualizaciones</h1>
    <p>Manifiesto activo: <a href="${base}/latest.json"><code>${base}/latest.json</code></a></p>
    <h3>Artefactos publicados</h3>
    <table>
      <thead><tr><th>Archivo</th><th>Tamaño</th><th>SHA-256</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="3"><em>Sin artefactos publicados.</em></td></tr>'}</tbody>
    </table>
  </main>
</body>
</html>`

  return new Response(html, {
    headers: {
      'content-type': 'text/html; charset=utf-8',
      'cache-control': 'no-cache',
      ...CORS_HEADERS,
    },
  })
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url)
    const path = decodeURIComponent(url.pathname.replace(/^\/+/, ''))

    if (request.method === 'OPTIONS') {
      return new Response(null, {
        status: 204,
        headers: { 'access-control-max-age': '86400', ...CORS_HEADERS },
      })
    }

    if (request.method === 'GET' && path === '') {
      return handleIndex(env, request)
    }

    if (path.startsWith('admin/')) {
      if (!(await authorized(request, env))) {
        return jsonResponse({ error: 'unauthorized' }, 403)
      }
      const target = path.slice('admin/'.length)
      if (request.method === 'PUT') {
        return handleUpload(target, request, env)
      }
      if (request.method === 'DELETE') {
        return handleDelete(target, env)
      }
      return jsonResponse({ error: 'method not allowed' }, 405)
    }

    if ((request.method === 'GET' || request.method === 'HEAD') && path.length > 0) {
      return handleDownload(path, env, request)
    }

    return new Response('Not found', { status: 404 })
  },
}
