// The thresholds page's changes: what is sent (a suggestion's name alone, never a list), and what the page holds and
// asks again after each answer.
import { QueryClient } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, ServerUnreachable, rememberCsrfToken } from './client'
import { FRESHNESS, POLL_STALLED_MS } from './freshness'
import {
  THRESHOLDS, THRESHOLD_OFFERS, afterChange, afterChangeSettled, offersPollInterval, sendChange, type ThresholdOffer, type Thresholds,
} from './thresholds'

const offer = {
  key: 'ride.ftp', made_at: '2026-03-08T23:00:00Z', value: 285.123456789, made_on: '2026-03-09', since: '2026-03-09',
  evidence: [], warnings: [],
} as unknown as ThresholdOffer

afterEach(() => vi.unstubAllGlobals())

describe('a change', () => {
  it('names a suggestion by its three values, to the last digit', async () => {
    const sent: [string, string, unknown][] = []
    vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
      sent.push([init.method ?? '', url, JSON.parse(String(init.body))])
      return new Response(null, { status: 204 })
    })
    rememberCsrfToken('made-up-token')
    const name = { key: 'ride.ftp', made_at: '2026-03-08T23:00:00Z', value: 285.123456789 }
    await sendChange({ kind: 'accept', offers: 'open', accept: [offer] })
    await sendChange({ kind: 'dismiss', offers: 'steps', dismiss: offer })
    await sendChange({ kind: 'remove', id: 7, value: 250 })
    await sendChange({ kind: 'set', sent: { since: null, values: [{ key: 'ride.ftp', value: 250 }] } })
    expect(sent).toEqual([
      ['POST', '/api/v1/thresholds/accept', { offers: 'open', accept: [name] }],
      ['POST', '/api/v1/thresholds/dismiss', { offers: 'steps', dismiss: name }],
      ['POST', '/api/v1/thresholds/remove', { id: 7, value: 250 }],
      ['POST', '/api/v1/thresholds/entries', { since: null, values: [{ key: 'ride.ftp', value: 250 }] }],
    ])
  })
})

describe('after a change', () => {
  const page = { today: '2026-03-18', keys: [] } as Thresholds

  it('shows its values at once and says that numbers are on their way', () => {
    const client = new QueryClient()
    client.setQueryData(FRESHNESS, { pending: false, stalled: false, why: [], outdated: true, changed: 'a' })
    afterChange(client, page)
    expect(client.getQueryData([THRESHOLDS])).toEqual(page)
    expect(client.getQueryData(FRESHNESS)).toEqual({ pending: true, stalled: false, why: [], outdated: true, changed: 'a' })
  })

  it('one that was put off changes no number', () => {
    const client = new QueryClient()
    afterChange(client, undefined)
    expect([client.getQueryData([THRESHOLDS]), client.getQueryData(FRESHNESS)]).toEqual([undefined, undefined])
  })

  it('asks again for what may have changed, also when the server never answered', () => {
    for (const error of [null, new ApiError(409, 'suggestion_gone'), new ApiError(404, 'not_found'), new ServerUnreachable('x')]) {
      const client = new QueryClient()
      const asked = vi.spyOn(client, 'invalidateQueries')
      afterChangeSettled(client, error)
      expect(asked.mock.calls.map(([filter]) => filter?.queryKey)).toEqual([FRESHNESS, [THRESHOLDS], [THRESHOLD_OFFERS]])
    }
  })

  it('asks nothing when nothing was stored', () => {
    for (const error of [new ApiError(422, 'day_refused'), new ApiError(409, 'busy')]) {
      const client = new QueryClient()
      const asked = vi.spyOn(client, 'invalidateQueries')
      afterChangeSettled(client, error)
      expect(asked).not.toHaveBeenCalled()
    }
  })
})

it('asks a list again only while files are still read for the resting heart rate', () => {
  const list = { offers: 'open' as const, items: [] }
  expect(offersPollInterval({ ...list, resting_hr_files: 'reading' })).toBe(POLL_STALLED_MS)
  expect(offersPollInterval({ ...list, resting_hr_files: 'read' })).toBe(false)
  expect(offersPollInterval({ ...list, resting_hr_files: 'unread' })).toBe(false) // nothing reads them before the next update
  expect(offersPollInterval(undefined)).toBe(false)
})
