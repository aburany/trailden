// Asking for last night: once, as the server says, and what the pages hold after it.
import { QueryClient } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { rememberCsrfToken } from './client'
import { HOME } from './home'
import { POLL_NIGHT_MS, SLEEP, afterLook, lookForLastNight, nightInterval, type SleepNow } from './sleep'

afterEach(() => { vi.unstubAllGlobals() })

const WAITS: SleepNow = { situation: 'waiting', running: true, look: true, failing: false }

describe('last night', () => {
  it('is asked for with a call that sends nothing', async () => {
    rememberCsrfToken('made-up')
    const asked: unknown[] = []
    vi.stubGlobal('fetch', async (path: string, init: RequestInit) => {
      asked.push([init.method, path, init.body])
      return new Response(JSON.stringify(WAITS), { headers: { 'Content-Type': 'application/json' } })
    })
    expect(await lookForLastNight()).toEqual(WAITS)
    expect(asked).toEqual([['POST', '/api/v1/sleep/look', '{}']])
  })

  it('once asked for is not asked for again, on Sleep and on Home, until the server is read again', () => {
    const client = new QueryClient()
    client.setQueryData([SLEEP], { now: WAITS, today: '2026-12-20' })
    client.setQueryData([HOME], { sleep: WAITS, today: '2026-12-20' })
    afterLook(client, WAITS)
    expect(client.getQueryData([SLEEP])).toEqual({ now: { ...WAITS, look: false }, today: '2026-12-20' })
    expect(client.getQueryData([HOME])).toEqual({ sleep: { ...WAITS, look: false }, today: '2026-12-20' })
    client.clear()
    afterLook(client, WAITS) // neither page was read: nothing is made up
    expect([client.getQueryData([SLEEP]), client.getQueryData([HOME])]).toEqual([undefined, undefined])
  })

  it('is waited for only while a fetch runs that may bring it', () => {
    expect([undefined, WAITS, { ...WAITS, running: false }, { ...WAITS, situation: 'here' as const }].map(nightInterval)).toEqual([false, POLL_NIGHT_MS, false, false])
  })
})
