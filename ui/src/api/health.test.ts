// What the page "Health" sends, and what an answer does to what the page holds.
import { QueryClient } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, ServerUnreachable, rememberCsrfToken } from './client'
import { HEALTH, healthOptions, type Health } from './health'

let asked: { method: string; path: string; body: unknown }[]

beforeEach(() => {
  asked = []
  rememberCsrfToken('made-up')
  vi.stubGlobal('fetch', async (path: string, init: RequestInit) => {
    asked.push({ method: init.method ?? 'GET', path, body: typeof init.body === 'string' ? JSON.parse(init.body) : undefined })
    return new Response(JSON.stringify({ today: '2026-12-20' }), { headers: { 'Content-Type': 'application/json' } })
  })
})
afterEach(() => { vi.unstubAllGlobals() })

describe('a value typed in on Health', () => {
  it('is in the body, never in the address, and the answer is shown at once', async () => {
    const client = new QueryClient()
    const { mutationFn, onSuccess, onError } = healthOptions(client)
    const sent = { day: '2026-12-20', height: { centimetres: 180 } }
    onSuccess(await mutationFn({ kind: 'type', sent }) as Health)
    await mutationFn({ kind: 'remove', id: 7 })
    expect(asked.map(({ method, path }) => `${method} ${path}`)).toEqual(['POST /api/v1/health/entries', 'DELETE /api/v1/health/entries/7'])
    expect(asked[0].body).toEqual(sent)
    expect(client.getQueryData([HEALTH])).toEqual({ today: '2026-12-20' })
    const again = () => client.getQueryState([HEALTH])?.isInvalidated
    onError(new ApiError(422, 'value_out_of_range'))
    expect(again()).toBe(false)
    onError(new ApiError(409, 'no_storage_key')) // the page then says so
    expect(again()).toBe(true)
    client.clear()
  })

  it('may be stored when no answer came: what is stored is asked again', () => {
    const client = new QueryClient()
    client.setQueryData([HEALTH], {})
    healthOptions(client).onError(new ServerUnreachable('no answer'))
    expect(client.getQueryState([HEALTH])?.isInvalidated).toBe(true)
    client.clear()
  })
})
