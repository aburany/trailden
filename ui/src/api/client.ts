// The one way the pages call the server (review S5, FACTS.md). Every call:
// - sends the browser's cookies for this site only (`credentials: "same-origin"`);
// - says it is a script's call (`X-Requested-With: XMLHttpRequest`): Cloudflare Access then answers an expired
//   login with 401 instead of a redirect to its login page, which a fetch would see as a network error;
// - on an unsafe method (not GET), sends the CSRF token from `GET /api/v1/me` in `X-CSRFToken` (the cookie is
//   HttpOnly) and the body as JSON. A refusal of the token (`csrf_failed`: the cookie changed, say on a first
//   visit with two tabs) forgets it, asks `me` again and sends the call once more, once.
// A 204 is success with no body. A 401, a network error or an answer that isn't JSON means the login ran out
// or the server is being updated: the page reloads, once (a second time within a minute it shows the error
// instead: no reload loop). Never while the browser says it is offline (the reload would show its "no
// internet" page instead of the app: the page shows the problem with a "Try again"), and never once the page
// is leaving (a browser may fail the calls still running then: a plain error). **Never for a background call**
// (`{ background: true }`: a poll asking again for an answer the page already shows, review of 7b, M2): an
// unreachable server is then a plain ServerUnreachable, the page keeps the answer it has and the next tick
// asks again; one tunnel error page during a poll must not reload the tab (and lose what is typed in a
// dialog). **And never for a save** (any unsafe call, and the `me` it asks its token from): a reload would throw
// away what was typed and look as if it was saved. The page stays, says that nothing was saved, and Save can be
// pressed again (`SaveProblem`, pages/Problem.tsx). An expired login (`login` on the error) is renewed by opening
// the app in another tab: the cookies are the browser's, so the save in this one then goes through. Only a
// page's own first question still reloads, and not while a form holds typed text (`holdReloads`, page fixes
// C4). Never an empty list. Every other error is
// an ApiError with the API's fixed `code`. A call made with a `signal` that the page then aborts (a stale request:
// heatmap round 2's detailed lines while the map moves on) fails with the browser's own AbortError, never as an
// unreachable server: nothing is reloaded or shown for it.

const JSON_TYPE = 'application/json'
const SAFE = new Set(['GET', 'HEAD', 'OPTIONS'])
const RELOAD_KEY = 'trailden.reloadedAt' // sessionStorage: UI state only, never data
const RELOAD_GAP_MS = 60_000
// Without sessionStorage (a private window may refuse it) the guard is in the address: the reload asks for the
// page with this parameter, and the page takes it out of the address again as it starts (installReloadGuards).
export const RELOADED_PARAM = 'reloaded'
const CSRF_FAILED = 'csrf_failed'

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

/** The server can't be read right now (the login ran out: `login`; an update, no network), and the page is not
 * being reloaded for it: the call was a save or a poll, the page was reloaded once in the last minute, the browser
 * is offline (`offline`), or the page is leaving. */
export class ServerUnreachable extends Error {
  readonly reason: string
  readonly offline: boolean
  readonly login: boolean

  constructor(reason: string, { offline = false, login = false }: { offline?: boolean; login?: boolean } = {}) {
    super(`server unreachable: ${reason}`)
    this.name = 'ServerUnreachable'
    this.reason = reason
    this.offline = offline
    this.login = login
  }
}

let csrfToken: string | null = null
let leaving = false // pagehide: the page is going away
let reloading = false // a reload has been asked for: what fails meanwhile is not shown
let reloadedByGuard = false // the address said ?reloaded=1 (the guard without sessionStorage)

/** `GET /api/v1/me` gives the token; the `me` query keeps it here. */
export function rememberCsrfToken(token: string): void {
  csrfToken = token
}

/** Whether this page has asked for a reload (a chunk that loads nothing meanwhile is not an error to show). */
export function isReloading(): boolean {
  return reloading
}

function isOffline(): boolean {
  return globalThis.navigator?.onLine === false
}

/** The address with ?reloaded=1 added (the guard without sessionStorage). */
function withReloadedMark(href: string): string {
  const url = new URL(href)
  url.searchParams.set(RELOADED_PARAM, '1')
  return url.toString()
}

/** Reload the page once. Returns false (no reload) when it was reloaded less than a minute ago, when the
 * browser is offline, or when the page is leaving. */
export function reloadOnce(reason: string, now: number = Date.now()): boolean {
  if (leaving || isOffline()) return false
  let storage: Storage | null
  try {
    storage = window.sessionStorage
    const last = Number(storage.getItem(RELOAD_KEY) ?? 0)
    if (now - last < RELOAD_GAP_MS) return false
    storage.setItem(RELOAD_KEY, String(now))
  } catch {
    storage = null
  }
  // No sessionStorage: the guard travels in the address. A page that came from such a reload doesn't reload
  // again until it has had a good answer.
  if (storage === null && reloadedByGuard) return false
  console.warn(`reloading the page (${reason})`)
  reloading = true
  if (storage !== null) window.location.reload()
  else window.location.replace(withReloadedMark(window.location.href))
  return true
}

/** The page files being loaded right now: the ones a page waits for, and the ones loaded ahead (lazyPage.ts). */
export const pageFiles = { awaited: 0, quiet: 0 }

/** Once, as the page starts (boot.ts), before the router reads the address:
 * - after an update an open tab asks for chunk files that no longer exist: Vite says so with
 *   `vite:preloadError`, and the page reloads (once);
 * - `pagehide` / `pageshow`: whether the page is leaving (no reload then), back when it is shown again (a page
 *   restored from the back/forward cache must reload again when it needs to);
 * - ?reloaded=1 (the guard without sessionStorage) is remembered and taken out of the address. */
export function installReloadGuards(): void {
  window.addEventListener('vite:preloadError', (event) => {
    // Loaded ahead, and nobody waits for one: nothing is reloaded for it. The page asks again when it is opened.
    if (pageFiles.quiet > 0 && pageFiles.awaited === 0) {
      event.preventDefault()
      return
    }
    // Reloading: Vite's own error is not needed. Not reloading (the guard, offline, leaving): Vite's error
    // stands, and the page's error screen shows it.
    if (reloadOnce('a page file is gone')) event.preventDefault()
  })
  window.addEventListener('pagehide', () => {
    leaving = true
  })
  window.addEventListener('pageshow', () => {
    leaving = false
  })
  const url = new URL(window.location.href)
  if (url.searchParams.has(RELOADED_PARAM)) {
    reloadedByGuard = true
    url.searchParams.delete(RELOADED_PARAM)
    window.history.replaceState(window.history.state, '', `${url.pathname}${url.search}${url.hash}`)
  }
}

/** How a call is made. `background`: a poll (an answer the page already shows asked again): an unreachable
 * server never reloads the page for it. `signal`: the page may cancel the call (its abort comes back as it is). */
export type RequestOptions = { background?: boolean; signal?: AbortSignal }

let held = 0 // forms open right now that hold what is typed (holdReloads)

/** While a form is open that holds what the athlete typed: no question of the page reloads it (page fixes, C4),
 * also not one whose first answer is still to come. Returns the release. (A save never reloads the page, with or
 * without this.) */
export function holdReloads(): () => void {
  held += 1
  let released = false
  return () => {
    if (!released) held -= 1
    released = true
  }
}

const LOGIN_RAN_OUT = 'the login ran out'

function unreachable(reason: string, options: RequestOptions, method: string): never {
  if (leaving) throw new ServerUnreachable(reason)
  if (isOffline()) throw new ServerUnreachable(reason, { offline: true })
  // A save never reloads (what is typed would be gone), nor does a poll, nor anything while a form is open.
  if (SAFE.has(method) && options.background !== true && held === 0) reloadOnce(reason)
  throw new ServerUnreachable(reason, { login: reason === LOGIN_RAN_OUT })
}

/** The token for a save. Asked from `me` in the background: this question is part of the save. */
async function token(): Promise<string> {
  if (csrfToken === null) {
    const me = await request<{ csrf_token: string }>('GET', '/api/v1/me', undefined, { background: true })
    csrfToken = me.csrf_token
  }
  return csrfToken
}

async function send<T>(method: string, path: string, body: unknown, options: RequestOptions): Promise<T> {
  const headers: Record<string, string> = { Accept: JSON_TYPE, 'X-Requested-With': 'XMLHttpRequest' }
  const init: RequestInit = { method, headers, credentials: 'same-origin', cache: 'no-store' }
  if (options.signal !== undefined) init.signal = options.signal
  if (!SAFE.has(method)) {
    headers['X-CSRFToken'] = await token()
    headers['Content-Type'] = JSON_TYPE
    init.body = JSON.stringify(body ?? {})
  }
  let response: Response
  try {
    response = await fetch(path, init)
  } catch (error) {
    if (options.signal?.aborted === true) throw error // cancelled by the page: not the server's doing
    return unreachable('no answer from the server', options, method)
  }
  if (response.status === 401) return unreachable(LOGIN_RAN_OUT, options, method)
  if (response.status === 204) {
    reloadedByGuard = false // a good answer: the guard in the address has done its work
    return undefined as T // success with no body (every answer of the API is JSON or a 204: a contract test)
  }
  if (!(response.headers.get('Content-Type') ?? '').startsWith(JSON_TYPE)) {
    return unreachable(`an answer that isn't JSON (${response.status})`, options, method)
  }
  let data: unknown
  try {
    data = await response.json()
  } catch (error) {
    if (options.signal?.aborted === true) throw error
    return unreachable('an answer that isn\'t JSON', options, method)
  }
  if (!response.ok) {
    const found = (data ?? {}) as { code?: unknown; detail?: unknown }
    const code = typeof found.code === 'string' ? found.code : 'unknown'
    throw new ApiError(response.status, code, Array.isArray(found.detail) ? (found.detail as ErrorDetail[]) : [])
  }
  reloadedByGuard = false
  return data as T
}

/** Call the API. `path` starts with `/api/`. A 204 resolves to `undefined`. `options.background`: a poll, which
 * never reloads the page (above). */
export async function request<T>(method: string, path: string, body?: unknown, options: RequestOptions = {}): Promise<T> {
  try {
    return await send<T>(method, path, body, options)
  } catch (error) {
    if (SAFE.has(method) || !(error instanceof ApiError && error.status === 403 && error.code === CSRF_FAILED)) {
      throw error
    }
    csrfToken = null // the token no longer matches the cookie: ask `me` for the current one, and try once more
    return send<T>(method, path, body, options)
  }
}
