// `me` is asked by every page: a page change within ME_STALE_MS uses the answer it has, and after it `me` (and
// with it the server's `today`) is asked again (review of 7.0).
import { QueryClient } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

let asked: number

beforeEach(() => {
  asked = 0
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(Date.UTC(2026, 2, 31, 21, 59, 50)) // ten seconds to midnight in Budapest
  vi.stubGlobal('fetch', async () => {
    asked += 1
    const today = Date.now() < Date.UTC(2026, 2, 31, 22) ? '2026-03-31' : '2026-04-01'
    return new Response(JSON.stringify({ today, csrf_token: 'made-up' }), {
      headers: { 'Content-Type': 'application/json; charset=utf-8' },
    })
  })
  vi.stubGlobal('window', { addEventListener: () => undefined })
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('me', () => {
  it('is asked again after a short while, so today is the server\'s today', async () => {
    const { ME_STALE_MS, meQuery } = await import('./me')
    expect(ME_STALE_MS).toBeGreaterThanOrEqual(1_000)
    expect(ME_STALE_MS).toBeLessThanOrEqual(60_000)
    const queries = new QueryClient()
    expect((await queries.fetchQuery(meQuery)).today).toBe('2026-03-31')
    vi.setSystemTime(Date.now() + 5_000) // a page change a moment later: the answer it has
    expect((await queries.fetchQuery(meQuery)).today).toBe('2026-03-31')
    expect(asked).toBe(1)
    vi.setSystemTime(Date.now() + ME_STALE_MS) // past midnight, and past the stale time
    expect((await queries.fetchQuery(meQuery)).today).toBe('2026-04-01')
    expect(asked).toBe(2)
    queries.clear()
  })
})
