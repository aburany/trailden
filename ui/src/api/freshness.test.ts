import { QueryClient, QueryObserver, environmentManager } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import {
  FRESHNESS, POLL_PENDING_MS, POLL_STALLED_MS, asPoll, cleared, freshnessQuery, freshnessReadQuery, pollInterval,
  type Freshness,
} from './freshness'

const state = (pending: boolean, stalled = false): Freshness => ({ pending, stalled, why: [], outdated: false })

describe('freshness', () => {
  it('asks again often while something is pending, slowly while it is stalled, and not otherwise', () => {
    expect(pollInterval(state(true))).toBe(POLL_PENDING_MS)
    // Stalled: nothing works on it, so the answer changes in minutes, not seconds (review of 7b, M1).
    expect(pollInterval(state(true, true))).toBe(POLL_STALLED_MS)
    expect(POLL_STALLED_MS).toBeGreaterThan(POLL_PENDING_MS)
    expect(pollInterval(state(false))).toBe(false)
    expect(pollInterval(undefined)).toBe(false)
  })
  it('refreshes the pages only when a pending state clears', () => {
    expect(cleared(true, false)).toBe(true)
    expect(cleared(false, false)).toBe(false)
    expect(cleared(undefined, false)).toBe(false) // the first answer: nothing to refresh
    expect(cleared(true, true)).toBe(false)
    expect(cleared(true, undefined)).toBe(false) // no answer (an error): wait for one
  })
  it('asks in the background once it holds an answer: a poll never reloads the page (review of 7b, M2)', () => {
    const client = new QueryClient()
    expect(asPoll(client, FRESHNESS)).toEqual({ background: false }) // the first answer: the page's own call
    client.setQueryData(FRESHNESS, state(true))
    expect(asPoll(client, FRESHNESS)).toEqual({ background: true })
  })
})

// Review of 7c, C1: a page that reads the frame's freshness answer must not poll it on a timer of its own. Each
// observer of a query keeps its own refetchInterval timer (TanStack Query); in 5.108.3 a query's every update
// restarts all its observers' timers, so two polling observers fire together and share one call (measured below,
// so the review's "2-3 times per 5 s" did not happen), but a page alone, or another version, would poll by itself.
describe('a page that reads the freshness answer', () => {
  /** How many times /freshness is asked in 20 s while something is pending, by observers with these options,
   * each subscribing 2.5 s after the one before (a page mounts after the frame); the answer is there already. */
  async function calls(...observers: (typeof freshnessReadQuery | typeof freshnessQuery)[]): Promise<number> {
    vi.useFakeTimers()
    // A browser's: TanStack schedules no poll where it thinks it runs on a server (here, no window).
    environmentManager.setIsServer(() => false)
    const client = new QueryClient()
    client.setQueryData(FRESHNESS, state(true))
    let asked = 0
    const queryFn = async () => {
      asked += 1
      return state(true)
    }
    const stops: (() => void)[] = []
    try {
      for (const options of observers) {
        stops.push(new QueryObserver(client, { ...options, queryFn }).subscribe(() => undefined))
        await vi.advanceTimersByTimeAsync(2_500)
      }
      const first = asked
      await vi.advanceTimersByTimeAsync(20_000)
      return asked - first
    } finally {
      stops.forEach((stop) => stop())
      client.clear()
      environmentManager.setIsServer(() => typeof window === 'undefined')
      vi.useRealTimers()
    }
  }

  it('adds no poll of its own: alone it asks nothing, with the frame only the frame asks', async () => {
    expect(freshnessReadQuery.refetchInterval).toBe(false)
    expect(await calls(freshnessReadQuery)).toBe(0)
    expect(await calls(freshnessQuery)).toBe(20_000 / POLL_PENDING_MS) // the frame alone: every 5 s
    expect(await calls(freshnessQuery, freshnessReadQuery)).toBe(20_000 / POLL_PENDING_MS)
  })
  it('would poll by itself with the frame\'s options (the way 7c read it)', async () => {
    expect(await calls(freshnessQuery, freshnessQuery)).toBe(20_000 / POLL_PENDING_MS) // shared: TanStack aligns them
    expect(await calls({ ...freshnessQuery })).toBeGreaterThan(0) // a page alone with them: a poll of its own
  })
})
