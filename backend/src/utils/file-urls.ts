/**
 * Absolute links to uploaded files for the answer prompt.
 *
 * The storage route resolves files by their ORIGINAL name
 * (`/api/storage/:conversationId/:originalName`), exactly like the frontend's
 * `getStorageUrl`. The stored (hashed) name, e.g. `Lalka prus_2CkD1A7YJ4JIle68.pdf`,
 * is only a storage key and returns 404 there, so the URL is built here, where
 * both names are known, instead of being guessed in Python.
 */

export interface PromptFile {
  original_name: string
  stored_name: string
  url: string | null
}

type HeaderValue = string | string[] | undefined

const HOST_RE = /^[a-z0-9.-]+(:\d+)?$/i

function firstHeader(value: HeaderValue): string {
  const raw = Array.isArray(value) ? value[0] : value
  return (raw || '').split(',')[0].trim()
}

/**
 * Origin for public file links: `PUBLIC_BASE_URL` when set, otherwise the origin
 * of the current request. Cloud Run terminates TLS and forwards plain HTTP, so
 * the scheme comes from `X-Forwarded-Proto` (Koa's `ctx.protocol` ignores it
 * while `app.proxy` is off). Returns null when no trustworthy origin is known.
 */
export function publicOrigin(
  request: { headers: Record<string, HeaderValue>; host?: string },
  publicBaseUrl: string | undefined = process.env.PUBLIC_BASE_URL,
): string | null {
  if (publicBaseUrl) return publicBaseUrl.replace(/\/+$/, '')
  const host = firstHeader(request.host || request.headers.host)
  if (!host || !HOST_RE.test(host)) return null
  const forwarded = firstHeader(request.headers['x-forwarded-proto']).toLowerCase()
  const isLocal = /^(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$/i.test(host)
  const scheme = forwarded === 'http' || forwarded === 'https' ? forwarded : isLocal ? 'http' : 'https'
  return `${scheme}://${host}`
}

export function storageFileUrl(origin: string, conversationId: string, originalName: string): string {
  return `${origin}/api/storage/${conversationId}/${encodeURIComponent(originalName)}`
}

export function promptFiles(
  files: { original_name: string; stored_name: string }[],
  conversationId: string,
  origin: string | null,
): PromptFile[] {
  return files.map((f) => ({
    original_name: f.original_name,
    stored_name: f.stored_name,
    url: origin ? storageFileUrl(origin, conversationId, f.original_name) : null,
  }))
}
