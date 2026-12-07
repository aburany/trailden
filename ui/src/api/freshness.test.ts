import { QueryClient } from '@tanstack/react-query'
import { describe, expect, it } from 'vitest'
import { FRESHNESS, POLL_PENDING_MS, POLL_STALLED_MS, asPoll, cleared, pollInterval, type Freshness } from './freshness'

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
