// The Garmin sync's calls: how often it asks, that the other pages are asked again when a run ends, and what a change
// sends.
import { QueryClient } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { GarminSync } from './garminSync'
import { GARMIN_SYNC, POLL_BUSY_MS, POLL_DUE_MS, POLL_ON_MS, askTheRest, ended, sendSyncChange, syncChangeOptions, syncInterval } from './garminSync'
import { request } from './client'

vi.mock('./client', async (original) => ({ ...await original<typeof import('./client')>(), request: vi.fn(async () => ({})) }))

const ON = { enabled: true, running: false, asked: false, last_run: 'a',
  next_run: '2026-12-20T15:00:00+01:00', result: 'ok' } as GarminSync

afterEach(() => vi.clearAllMocks())

it('is asked often during a run or when one is due, now and then while on, never while off', () => {
  const now = Date.parse('2026-12-20T14:40:00+01:00')
  expect(syncInterval({ ...ON, next_run: null }, now)).toBe(POLL_DUE_MS)
  expect(syncInterval({ ...ON, next_run: '2026-12-20T14:30:00+01:00' }, now)).toBe(POLL_DUE_MS)
  expect(syncInterval({ ...ON, next_run: null, result: 'no_key' }, now)).toBe(POLL_ON_MS)
  expect(syncInterval(undefined)).toBe(false)
  expect(syncInterval({ ...ON, enabled: false, running: true })).toBe(false)
  expect(syncInterval(ON, now)).toBe(POLL_ON_MS)
  expect(syncInterval({ ...ON, running: true })).toBe(POLL_BUSY_MS)
  expect(syncInterval({ ...ON, asked: true })).toBe(POLL_BUSY_MS)
})

describe('a run', () => {
  it('has ended when it was on and is not, or another one is the last', () => {
    expect(ended(undefined, ON)).toBe(false)
    expect(ended(ON, ON)).toBe(false)
    expect(ended(ON, { ...ON, running: true })).toBe(false)
    expect(ended({ ...ON, asked: true }, { ...ON, running: true })).toBe(false)
    expect(ended({ ...ON, running: true }, { ...ON, last_run: 'b' })).toBe(true)
    expect(ended(ON, { ...ON, last_run: 'b' })).toBe(true)
  })

  it('that ended has every other question asked again', () => {
    const client = new QueryClient()
    client.setQueryData([GARMIN_SYNC], ON)
    client.setQueryData(['workouts', 1], {})
    client.setQueryData(['freshness'], {})
    askTheRest(client)
    expect(client.getQueryState([GARMIN_SYNC])?.isInvalidated).toBe(false)
    expect(client.getQueryState(['workouts', 1])?.isInvalidated).toBe(true)
    expect(client.getQueryState(['freshness'])?.isInvalidated).toBe(true)
    client.clear()
  })
})

describe('a change', () => {
  it('sends the switch or the button, and shows the answer at once', async () => {
    await sendSyncChange('on')
    await sendSyncChange('off')
    await sendSyncChange('now')
    expect(vi.mocked(request).mock.calls).toEqual([
      ['PUT', '/api/v1/garmin-sync', { enabled: true }], ['PUT', '/api/v1/garmin-sync', { enabled: false }],
      ['POST', '/api/v1/garmin-sync/run'],
    ])
    const client = new QueryClient()
    syncChangeOptions(client).onSuccess(ON)
    expect(client.getQueryData([GARMIN_SYNC])).toBe(ON)
    syncChangeOptions(client).onError()
    expect(client.getQueryState([GARMIN_SYNC])?.isInvalidated).toBe(true)
    client.clear()
  })
})
