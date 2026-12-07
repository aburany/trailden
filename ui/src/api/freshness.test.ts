import { describe, expect, it } from 'vitest'
import { POLL_PENDING_MS, cleared, pollInterval, type Freshness } from './freshness'

const state = (pending: boolean, stalled = false): Freshness => ({ pending, stalled, why: [], outdated: false })

describe('freshness', () => {
  it('asks again often while something is pending, stalled too, and not otherwise', () => {
    expect(pollInterval(state(true))).toBe(POLL_PENDING_MS)
    expect(pollInterval(state(true, true))).toBe(POLL_PENDING_MS)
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
})
