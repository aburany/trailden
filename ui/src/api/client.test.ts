// The fetch wrapper (review S5): the headers it sends, the token on unsafe calls, and "reload once" for an
// expired login, a network error and an answer that isn't JSON.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

type Call = { url: string; init: RequestInit }

let calls: Call[]
let answers: (() => Response | Promise<Response>)[]
let reloads: number
let storage: Map<string, string>

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json; charset=utf-8' } })
}

async function client() {
  vi.resetModules() // the token lives in the module: a fresh one per test
  return import('./client')
}

beforeEach(() => {
  calls = []
  answers = []
  reloads = 0
  storage = new Map()
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    calls.push({ url, init })
    const next = answers.shift()
    if (next === undefined) throw new Error('no answer prepared')
    return next()
  })
  vi.stubGlobal('window', {
    location: { reload: () => { reloads += 1 } },
    sessionStorage: {
      getItem: (key: string) => storage.get(key) ?? null,
      setItem: (key: string, value: string) => storage.set(key, value),
    },
    addEventListener: () => undefined,
  })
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
