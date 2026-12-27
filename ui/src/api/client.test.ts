// The fetch wrapper (review S5, and the review of 7.0: S2, S5, csrf_failed, the reload guard without
// sessionStorage): the headers it sends, the token on unsafe calls, a 204, and "reload once" for an expired
// login, a network error and an answer that isn't JSON, but never offline and never while the page leaves.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

type Call = { url: string; init: RequestInit }
type Listener = (event: { preventDefault: () => void }) => void

let calls: Call[]
let answers: (() => Response | Promise<Response>)[]
let reloads: number
let replaced: string[] // location.replace: the reload of the guard without sessionStorage
let addressNow: string[] // history.replaceState: what the address became
let storage: Map<string, string>
let storageWorks: boolean
let listeners: Map<string, Listener[]>
let href: string

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json; charset=utf-8' } })
}

async function client() {
  vi.resetModules() // the token and the flags live in the module: a fresh one per test
  return import('./client')
}

/** Fire one of the window events installReloadGuards listens to; true when the handler prevented its default. */
function fire(name: string): boolean {
  let prevented = false
  for (const listener of listeners.get(name) ?? []) listener({ preventDefault: () => { prevented = true } })
  return prevented
}

const networkError = () => Promise.reject(new TypeError('Failed to fetch'))

beforeEach(() => {
  calls = []
  answers = []
  reloads = 0
  replaced = []
  addressNow = []
  storage = new Map()
  storageWorks = true
  listeners = new Map()
  href = 'https://trailden.example.invalid/workouts?page=2#lap-3'
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    calls.push({ url, init })
    const next = answers.shift()
    if (next === undefined) throw new Error('no answer prepared')
    return next()
  })
  const sessionStorage = {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => storage.set(key, value),
  }
  vi.stubGlobal('window', {
    location: {
      get href() { return href },
      reload: () => { reloads += 1 },
      replace: (to: string) => { replaced.push(to) },
    },
    history: { state: null, replaceState: (_state: unknown, _title: string, to: string) => { addressNow.push(to) } },
    get sessionStorage() {
      if (!storageWorks) throw new DOMException('The operation is insecure.', 'SecurityError')
      return sessionStorage
    },
    addEventListener: (name: string, listener: Listener) => {
      listeners.set(name, [...(listeners.get(name) ?? []), listener])
    },
  })
  vi.stubGlobal('navigator', { onLine: true })
  vi.spyOn(console, 'warn').mockImplementation(() => undefined)
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('every call', () => {
  it('says it is a script and keeps the cookies to this site', async () => {
    const { request } = await client()
    answers.push(() => json(200, { ok: 1 }))
    expect(await request('GET', '/api/v1/me')).toEqual({ ok: 1 })
    const headers = calls[0].init.headers as Record<string, string>
    expect(headers['X-Requested-With']).toBe('XMLHttpRequest')
    expect(calls[0].init.credentials).toBe('same-origin')
    expect(headers['X-CSRFToken']).toBeUndefined()
    expect(calls[0].init.body).toBeUndefined()
  })

  it('sends the CSRF token from GET me on an unsafe call, and the body as JSON', async () => {
    const { request } = await client()
    answers.push(() => json(200, { csrf_token: 'made-up-token' }), () => json(200, { home_zone: 'Europe/Vienna' }))
    await request('PUT', '/api/v1/me/home-zone', { home_zone: 'Europe/Vienna' })
    expect(calls.map((call) => [call.init.method, call.url])).toEqual([
      ['GET', '/api/v1/me'], ['PUT', '/api/v1/me/home-zone']])
    const headers = calls[1].init.headers as Record<string, string>
    expect(headers['X-CSRFToken']).toBe('made-up-token')
    expect(headers['Content-Type']).toBe('application/json')
    expect(calls[1].init.body).toBe('{"home_zone":"Europe/Vienna"}')
  })

  it('uses the token the me query remembered', async () => {
    const { rememberCsrfToken, request } = await client()
    rememberCsrfToken('remembered')
    answers.push(() => json(200, {}))
    await request('PUT', '/api/v1/me/home-zone', {})
    expect(calls).toHaveLength(1)
    expect((calls[0].init.headers as Record<string, string>)['X-CSRFToken']).toBe('remembered')
  })
})

describe('errors', () => {
  it('carry the API\'s code and detail', async () => {
    const { ApiError, request } = await client()
    answers.push(() => json(422, { code: 'zone_refused', detail: [{ loc: ['body', 'home_zone'], type: 'zone_refused' }] }))
    const error = await request('GET', '/api/v1/x').catch((found: unknown) => found)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ status: 422, code: 'zone_refused', detail: [{ loc: ['body', 'home_zone'] }] })
    expect(reloads).toBe(0)
  })

  it.each([
    ['an expired login (401)', () => new Response('', { status: 401 })],
    ['an answer that is not JSON', () => new Response('<!doctype html>', { headers: { 'Content-Type': 'text/html' } })],
    ['a plain-text refusal', () => new Response('Forbidden\n', { status: 403, headers: { 'Content-Type': 'text/plain' } })],
    ['no answer at all', () => Promise.reject(new TypeError('Failed to fetch'))],
  ])('reload the page once on %s, never twice in a minute', async (_, answer) => {
    const { ServerUnreachable, request } = await client()
    answers.push(answer, answer)
    await expect(request('GET', '/api/v1/me')).rejects.toBeInstanceOf(ServerUnreachable)
    expect(reloads).toBe(1)
    await expect(request('GET', '/api/v1/me')).rejects.toBeInstanceOf(ServerUnreachable)
    expect(reloads).toBe(1) // the guard: no reload loop
  })

  it('reloads again after a minute', async () => {
    const { reloadOnce } = await client()
    expect(reloadOnce('x', 1_000_000)).toBe(true)
    expect(reloadOnce('x', 1_030_000)).toBe(false)
    expect(reloadOnce('x', 1_061_000)).toBe(true)
    expect(reloads).toBe(2)
  })
})

describe('a background call (a poll, review of 7b M2)', () => {
  it.each([
    ['an expired login (401)', () => new Response('', { status: 401 })],
    ['a tunnel\'s error page (an HTML 502)', () => new Response('<!doctype html><title>502</title>', {
      status: 502, headers: { 'Content-Type': 'text/html' } })],
    ['an answer whose JSON is broken', () => new Response('{"pending":', {
      headers: { 'Content-Type': 'application/json' } })],
    ['no answer at all', networkError],
  ])('never reloads the page on %s: a plain ServerUnreachable, and the next call asks again', async (_, answer) => {
    const { ServerUnreachable, isReloading, request } = await client()
    answers.push(answer, answer, () => json(200, { pending: false }))
    for (let i = 0; i < 2; i += 1) {
      const error = await request('GET', '/api/v1/freshness', undefined, { background: true }).catch((found: unknown) => found)
      expect(error).toBeInstanceOf(ServerUnreachable)
      expect(error).toMatchObject({ offline: false })
    }
    expect(await request('GET', '/api/v1/freshness', undefined, { background: true })).toEqual({ pending: false })
    expect([reloads, replaced.length, storage.size, isReloading()]).toEqual([0, 0, 0, false])
    // The guard is not spent: the page's own call that meets the same still reloads (once).
    answers.push(answer)
    await expect(request('GET', '/api/v1/me')).rejects.toBeInstanceOf(ServerUnreachable)
    expect(reloads).toBe(1)
  })

  it('still says offline when the browser is', async () => {
    const { request } = await client()
    vi.stubGlobal('navigator', { onLine: false })
    answers.push(networkError)
    const error = await request('GET', '/api/v1/freshness', undefined, { background: true }).catch((found: unknown) => found)
    expect(error).toMatchObject({ offline: true })
    expect(reloads).toBe(0)
  })

  it('gets the API\'s errors as any call does', async () => {
    const { ApiError, request } = await client()
    answers.push(() => json(404, { code: 'not_found' }))
    const error = await request('GET', '/api/v1/workouts/7/route', undefined, { background: true }).catch((found: unknown) => found)
    expect(error).toBeInstanceOf(ApiError)
    expect(reloads).toBe(0)
  })
})

describe('while a form holds what is typed (page fixes, C4)', () => {
  it('never reloads for a page\'s own question, and does again once the form is closed', async () => {
    const { ServerUnreachable, holdReloads, request } = await client()
    const release = holdReloads()
    const other = holdReloads()
    release()
    release() // twice is once
    answers.push(networkError, networkError)
    await expect(request('GET', '/api/v1/workouts/7')).rejects.toBeInstanceOf(ServerUnreachable)
    expect([reloads, storage.size]).toEqual([0, 0])
    other()
    await expect(request('GET', '/api/v1/workouts/7')).rejects.toBeInstanceOf(ServerUnreachable)
    expect(reloads).toBe(1)
  })
})

describe('a save (every unsafe call)', () => {
  const failures: [string, () => Response | Promise<Response>, boolean][] = [
    ['an expired login', () => new Response('', { status: 401 }), true],
    ['no answer', networkError, false],
    ['the tunnel\'s error page', () => new Response('<html>', { status: 502, headers: { 'Content-Type': 'text/html' } }), false],
  ]
  it.each(failures)('never reloads the page, which would lose what is typed: %s', async (_name, answer, login) => {
    const { request, rememberCsrfToken } = await client()
    rememberCsrfToken('made-up-token')
    answers.push(answer, answer, answer)
    for (const [method, path] of [['PUT', '/api/v1/workouts/7/edit'], ['POST', '/api/v1/thresholds/entries'], ['DELETE', '/api/v1/x/7']]) {
      await expect(request(method, path, { name: 'typed' })).rejects.toMatchObject({ name: 'ServerUnreachable', login, offline: false })
    }
    expect([reloads, storage.size, replaced.length]).toEqual([0, 0, 0])
  })

  it('nor for the question it asks its token with', async () => {
    const { request } = await client()
    answers.push(() => new Response('', { status: 401 }))
    await expect(request('PUT', '/api/v1/me/home-zone', { home_zone: 'x' })).rejects.toMatchObject({ login: true })
    expect(calls.map((call) => call.url)).toEqual(['/api/v1/me'])
    expect(reloads).toBe(0)
  })

  it('goes through when it is pressed again after the login in another tab', async () => {
    const { request, rememberCsrfToken } = await client()
    rememberCsrfToken('made-up-token')
    answers.push(() => new Response('', { status: 401 }), () => json(200, { saved: true }))
    await expect(request('PUT', '/api/v1/workouts/7/edit', { name: 'typed' })).rejects.toMatchObject({ login: true })
    await expect(request('PUT', '/api/v1/workouts/7/edit', { name: 'typed' })).resolves.toEqual({ saved: true })
    expect(calls[1].init.body).toBe('{"name":"typed"}')
  })
})

describe('a call the page no longer needs (heatmap round 2)', () => {
  it('is cancelled by its signal: the abort comes back as it is, never "unreachable", never a reload', async () => {
    const { ServerUnreachable, rememberCsrfToken, request } = await client()
    rememberCsrfToken('made-up-token')
    const stop = new AbortController()
    answers.push(() => {
      stop.abort()
      return Promise.reject(new DOMException('The operation was aborted.', 'AbortError'))
    })
    const error = await request('POST', '/api/v1/heatmap/detail', { year: null }, { signal: stop.signal })
      .catch((found: unknown) => found)
    expect(error).not.toBeInstanceOf(ServerUnreachable)
    expect(error).toMatchObject({ name: 'AbortError' })
    expect(calls[0].init.signal).toBe(stop.signal)
    expect(calls).toHaveLength(1)
    expect(reloads).toBe(0)
  })

  it('still says "unreachable" for a failure while its signal was not used', async () => {
    const { ServerUnreachable, request } = await client()
    const stop = new AbortController()
    answers.push(networkError)
    const error = await request('GET', '/api/v1/heatmap', undefined, { signal: stop.signal, background: true })
      .catch((found: unknown) => found)
    expect(error).toBeInstanceOf(ServerUnreachable)
    expect(reloads).toBe(0) // a background call never reloads
  })
})

describe('a 204', () => {
  it.each([
    ['with the JSON type Ninja sends', { 'Content-Type': 'application/json; charset=utf-8' }],
    ['with no type at all', {}],
  ])('is success with no body (%s), never a reload', async (_, headers) => {
    const { rememberCsrfToken, request } = await client()
    rememberCsrfToken('made-up-token')
    answers.push(() => new Response(null, { status: 204, headers }))
    await expect(request('DELETE', '/api/v1/x')).resolves.toBeUndefined()
    answers.push(() => new Response(null, { status: 204, headers }))
    await expect(request('GET', '/api/v1/x')).resolves.toBeUndefined()
    expect(reloads).toBe(0)
  })
})

describe('offline', () => {
  it('shows the problem with a "Try again" instead of reloading', async () => {
    const { ServerUnreachable, request } = await client()
    vi.stubGlobal('navigator', { onLine: false })
    answers.push(networkError)
    const error = await request('GET', '/api/v1/me').catch((found: unknown) => found)
    expect(error).toBeInstanceOf(ServerUnreachable)
    expect(error).toMatchObject({ offline: true })
    expect(reloads).toBe(0)
    expect(storage.size).toBe(0) // the guard isn't spent: back online, a reload can still happen
  })

  it('lets Vite\'s error about a missing page file stand (the error screen), no reload', async () => {
    const { installReloadGuards } = await client()
    installReloadGuards()
    vi.stubGlobal('navigator', { onLine: false })
    expect(fire('vite:preloadError')).toBe(false)
    vi.stubGlobal('navigator', { onLine: true })
    expect(fire('vite:preloadError')).toBe(true) // online: the reload, and Vite's error cancelled
    expect(reloads).toBe(1)
  })

  it('takes no notice of a file loaded ahead that fails (nobody waits for it), unless a page waits too', async () => {
    const { installReloadGuards, pageFiles } = await client()
    installReloadGuards()
    pageFiles.quiet = 1
    expect(fire('vite:preloadError')).toBe(true) // Vite's error cancelled
    expect(reloads).toBe(0)
    pageFiles.awaited = 1
    fire('vite:preloadError')
    expect(reloads).toBe(1)
  })

  it('reloads again as usual when the browser says nothing (no navigator.onLine)', async () => {
    const { ServerUnreachable, request } = await client()
    vi.stubGlobal('navigator', {})
    answers.push(networkError)
    await expect(request('GET', '/api/v1/me')).rejects.toBeInstanceOf(ServerUnreachable)
    expect(reloads).toBe(1)
  })
})

describe('a page that is leaving', () => {
  it('fails a call with a plain error, never a reload; shown again, it reloads as usual', async () => {
    const { ServerUnreachable, installReloadGuards, request } = await client()
    installReloadGuards()
    fire('pagehide')
    answers.push(networkError, () => new Response('', { status: 401 }))
    for (let i = 0; i < 2; i += 1) {
      const error = await request('GET', '/api/v1/me').catch((found: unknown) => found)
      expect(error).toBeInstanceOf(ServerUnreachable)
      expect(error).toMatchObject({ offline: false })
    }
    expect(fire('vite:preloadError')).toBe(false)
    expect(reloads).toBe(0)
    fire('pageshow') // back from the back/forward cache
    answers.push(networkError)
    await expect(request('GET', '/api/v1/me')).rejects.toBeInstanceOf(ServerUnreachable)
    expect(reloads).toBe(1)
  })
})

describe('a refused CSRF token', () => {
  it('is forgotten, asked of me again, and the call sent once more', async () => {
    const { rememberCsrfToken, request } = await client()
    rememberCsrfToken('old-token')
    answers.push(
      () => json(403, { code: 'csrf_failed' }),
      () => json(200, { csrf_token: 'new-token' }),
      () => json(200, { home_zone: 'Europe/Vienna' }),
    )
    expect(await request('PUT', '/api/v1/me/home-zone', { home_zone: 'Europe/Vienna' })).toEqual({ home_zone: 'Europe/Vienna' })
    expect(calls.map((call) => [call.init.method, call.url, (call.init.headers as Record<string, string>)['X-CSRFToken']])).toEqual([
      ['PUT', '/api/v1/me/home-zone', 'old-token'],
      ['GET', '/api/v1/me', undefined],
      ['PUT', '/api/v1/me/home-zone', 'new-token'],
    ])
    expect(calls[2].init.body).toBe('{"home_zone":"Europe/Vienna"}')
  })

  it('a second time is the error: no loop', async () => {
    const { ApiError, rememberCsrfToken, request } = await client()
    rememberCsrfToken('old-token')
    answers.push(
      () => json(403, { code: 'csrf_failed' }),
      () => json(200, { csrf_token: 'new-token' }),
      () => json(403, { code: 'csrf_failed' }),
    )
    const error = await request('PUT', '/api/v1/me/home-zone', {}).catch((found: unknown) => found)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ status: 403, code: 'csrf_failed' })
    expect(calls).toHaveLength(3)
  })

  it('only for that code: another 403 is the answer', async () => {
    const { ApiError, rememberCsrfToken, request } = await client()
    rememberCsrfToken('token')
    answers.push(() => json(403, { code: 'forbidden' }))
    await expect(request('PUT', '/api/v1/me/home-zone', {})).rejects.toBeInstanceOf(ApiError)
    expect(calls).toHaveLength(1)
  })
})

describe('the reload guard without sessionStorage', () => {
  it('puts ?reloaded=1 in the address instead, keeping the query and the place', async () => {
    const { ServerUnreachable, isReloading, request } = await client()
    storageWorks = false
    answers.push(networkError)
    await expect(request('GET', '/api/v1/me')).rejects.toBeInstanceOf(ServerUnreachable)
    expect(replaced).toEqual(['https://trailden.example.invalid/workouts?page=2&reloaded=1#lap-3'])
    expect(reloads).toBe(0)
    expect(isReloading()).toBe(true)
  })

  it('takes it out of the address as the page starts, and then does not reload again', async () => {
    const { ServerUnreachable, installReloadGuards, request } = await client()
    storageWorks = false
    href = 'https://trailden.example.invalid/workouts?page=2&reloaded=1#lap-3'
    installReloadGuards()
    expect(addressNow).toEqual(['/workouts?page=2#lap-3'])
    answers.push(networkError)
    await expect(request('GET', '/api/v1/me')).rejects.toBeInstanceOf(ServerUnreachable)
    expect(replaced).toEqual([]) // no reload loop
    expect(reloads).toBe(0)
  })

  it('after a good answer, a later failure reloads again', async () => {
    const { ServerUnreachable, installReloadGuards, request } = await client()
    storageWorks = false
    href = 'https://trailden.example.invalid/?reloaded=1'
    installReloadGuards()
    answers.push(() => json(200, {}), networkError)
    await request('GET', '/api/v1/me')
    await expect(request('GET', '/api/v1/me')).rejects.toBeInstanceOf(ServerUnreachable)
    expect(replaced).toEqual(['https://trailden.example.invalid/?reloaded=1'])
  })

  it('leaves the address alone when it has no mark', async () => {
    const { installReloadGuards } = await client()
    installReloadGuards()
    expect(addressNow).toEqual([])
  })
})
