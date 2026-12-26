// Asking again while a fetch runs, the sign-in address, and what a change does to what the pages hold.
import { QueryClient } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, rememberCsrfToken } from './client'
import { typedOptions, WEIGHT, type Weight } from './weight'
import { askSignIn, linkOptions, POLL_RUNNING_MS, runningInterval, WITHINGS, type Withings } from './withings'

let asked: { method: string; path: string; body: unknown }[]
let answer: unknown

beforeEach(() => {
  asked = []
  rememberCsrfToken('made-up')
  vi.stubGlobal('fetch', async (path: string, init: RequestInit) => {
    asked.push({ method: init.method ?? 'GET', path, body: typeof init.body === 'string' ? JSON.parse(init.body) : undefined })
    return new Response(JSON.stringify(answer), { headers: { 'Content-Type': 'application/json' } })
  })
})
afterEach(() => { vi.unstubAllGlobals() })

const stale = (client: QueryClient, key: string) => client.getQueryState([key])?.isInvalidated === true

describe('the Withings part', () => {
  it('asks again only while a fetch runs', () => {
    expect([undefined, { running: false }, { running: true }].map((found) => runningInterval(found as Withings | undefined)))
      .toEqual([false, false, POLL_RUNNING_MS])
  })

  it('goes to the sign-in page of Withings and nowhere else', async () => {
    answer = { url: 'https://account.withings.com/oauth2_user/authorize2?state=x' }
    expect(await askSignIn()).toBe('https://account.withings.com/oauth2_user/authorize2?state=x')
    for (const url of ['https://account.withings.com.evil.invalid/', 'javascript:alert(1)', '//evil.invalid']) {
      answer = { url }
      await expect(askSignIn()).rejects.toThrow('not the sign-in page')
    }
  })

  it('sends his answer about the weights, and asks for them again after a disconnect', async () => {
    const client = new QueryClient()
    client.setQueryData([WEIGHT], {})
    const { mutationFn, onSuccess, onError } = linkOptions(client)
    answer = { connected: false }
    const change = { kind: 'disconnect', keepWeights: false } as const
    onSuccess(await mutationFn(change), change)
    expect(asked).toEqual([{ method: 'POST', path: '/api/v1/withings/disconnect', body: { keep_weights: false } }])
    expect(client.getQueryData([WITHINGS])).toEqual({ connected: false })
    expect(stale(client, WEIGHT)).toBe(true)
    onError(new ApiError(409, 'not_connected'))
    expect(stale(client, WITHINGS)).toBe(true)
    client.clear()
  })
})

describe('a weight typed in', () => {
  it('replaces the page\'s data at once; a refused value asks nothing again', async () => {
    const client = new QueryClient()
    const { mutationFn, onSuccess, onError } = typedOptions(client)
    answer = { days: ['2026-12-20'] }
    onSuccess(await mutationFn({ kind: 'type', day: '2026-12-20', kilograms: 71.4 }) as Weight)
    await mutationFn({ kind: 'remove', day: '2026-12-20' })
    expect(asked).toEqual([
      { method: 'PUT', path: '/api/v1/weight/typed', body: { day: '2026-12-20', kilograms: 71.4 } },
      { method: 'DELETE', path: '/api/v1/weight/typed?day=2026-12-20', body: {} }])
    expect(client.getQueryData([WEIGHT])).toEqual(answer)
    onError(new ApiError(422, 'value_out_of_range'))
    expect(stale(client, WEIGHT)).toBe(false)
    onError(new ApiError(404, 'not_found'))
    expect(stale(client, WEIGHT)).toBe(true)
    client.clear()
  })
})
