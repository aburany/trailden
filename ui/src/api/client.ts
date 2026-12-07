// The one way the pages call the server (review S5, FACTS.md). Every call:
// - sends the browser's cookies for this site only (`credentials: "same-origin"`);
// - says it is a script's call (`X-Requested-With: XMLHttpRequest`): Cloudflare Access then answers an expired
//   login with 401 instead of a redirect to its login page, which a fetch would see as a network error;
// - on an unsafe method (not GET), sends the CSRF token from `GET /api/v1/me` in `X-CSRFToken` (the cookie is
//   HttpOnly) and the body as JSON.
// A 401, a network error or an answer that isn't JSON means the login ran out or the server is being updated:
// the page reloads, once (a second time within a minute it shows the error instead: no reload loop). Never an
// empty list. Every other error is an ApiError with the API's fixed `code`.

const JSON_TYPE = 'application/json'
const SAFE = new Set(['GET', 'HEAD', 'OPTIONS'])
const RELOAD_KEY = 'trailden.reloadedAt' // sessionStorage: UI state only, never data
const RELOAD_GAP_MS = 60_000

export type ErrorDetail = { loc: (string | number)[]; type: string }

/** An answer of the API other than 2xx: its fixed code (`zone_refused`, `not_found`, ...). */
export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly detail: ErrorDetail[]

  constructor(status: number, code: string, detail: ErrorDetail[] = []) {
    super(`${status} ${code}`)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.detail = detail
  }
}

/** The server can't be read right now (the login ran out, an update, no network), and the page has already
 * been reloaded once in the last minute. */
export class ServerUnreachable extends Error {
  readonly reason: string

  constructor(reason: string) {
    super(`server unreachable: ${reason}`)
    this.name = 'ServerUnreachable'
    this.reason = reason
  }
}

let csrfToken: string | null = null

/** `GET /api/v1/me` gives the token; the `me` query keeps it here. */
export function rememberCsrfToken(token: string): void {
  csrfToken = token
}

/** Reload the page once. Returns false (no reload) when it was reloaded less than a minute ago. */
export function reloadOnce(reason: string, now: number = Date.now()): boolean {
  let last = 0
  try {
    last = Number(window.sessionStorage.getItem(RELOAD_KEY) ?? 0)
    if (now - last < RELOAD_GAP_MS) return false
    window.sessionStorage.setItem(RELOAD_KEY, String(now))
  } catch {
    // No sessionStorage (a private window may refuse it): reload anyway, the browser's own loop guard is enough.
  }
  console.warn(`reloading the page (${reason})`)
  window.location.reload()
  return true
}

/** After an update, an open tab asks for chunk files that no longer exist: Vite says so with this event. */
export function installReloadGuards(): void {
  window.addEventListener('vite:preloadError', (event) => {
    // Reloading: Vite's own error is not needed. Not reloading (the guard): Vite's error stands.
    if (reloadOnce('a page file is gone')) event.preventDefault()
  })
}

function unreachable(reason: string): never {
  reloadOnce(reason)
  throw new ServerUnreachable(reason)
}

async function token(): Promise<string> {
  if (csrfToken === null) {
    const me = await request<{ csrf_token: string }>('GET', '/api/v1/me')
    csrfToken = me.csrf_token
  }
  return csrfToken
}

/** Call the API. `path` starts with `/api/`. */
export async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { Accept: JSON_TYPE, 'X-Requested-With': 'XMLHttpRequest' }
  const init: RequestInit = { method, headers, credentials: 'same-origin', cache: 'no-store' }
  if (!SAFE.has(method)) {
    headers['X-CSRFToken'] = await token()
    headers['Content-Type'] = JSON_TYPE
    init.body = JSON.stringify(body ?? {})
  }
  let response: Response
  try {
    response = await fetch(path, init)
  } catch {
    return unreachable('no answer from the server')
  }
  if (response.status === 401) return unreachable('the login ran out')
  if (!(response.headers.get('Content-Type') ?? '').startsWith(JSON_TYPE)) {
    return unreachable(`an answer that isn't JSON (${response.status})`)
  }
  let data: unknown
  try {
    data = await response.json()
  } catch {
    return unreachable('an answer that isn\'t JSON')
  }
  if (!response.ok) {
    const found = (data ?? {}) as { code?: unknown; detail?: unknown }
    const code = typeof found.code === 'string' ? found.code : 'unknown'
    throw new ApiError(response.status, code, Array.isArray(found.detail) ? (found.detail as ErrorDetail[]) : [])
  }
  return data as T
}
