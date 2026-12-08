// The heatmap's address and poll (step 7c, phase C): the year and the sport in the address, nothing else read from
// it; asked again only while a line is pending.
import { describe, expect, it } from 'vitest'
import { POLL_STALLED_MS } from './freshness'
import { HEATMAP_POLL_MS, heatmapHref, heatmapPollInterval, viewOf, yearsOf, type Heatmap } from './heatmap'

const view = (query: string) => viewOf(new URLSearchParams(query))
const answer = (pending: boolean, missing = false): Heatmap => ({
  year: 2026, sport: null, lines: [], points: 0, capped: false, pending, missing, outdated: false,
})

describe('the heatmap\'s address', () => {
  it('reads a year and a sport, nothing else', () => {
    expect(view('year=2026&sport=run')).toEqual({ year: 2026, sport: 'run' })
    expect(view('')).toEqual({ year: null, sport: null })
    for (const wrong of ['year=1899', 'year=9999', 'year=26', 'year=2026.5', 'sport=flying', 'sport=__proto__',
      'south=10&west=20&north=11&east=21', 'zoom=12&center=1,2']) {
      expect(view(wrong)).toEqual({ year: null, sport: null })
    }
  })
  it('writes a year and a sport, and never more', () => {
    expect(heatmapHref({ year: null, sport: null })).toBe('/heatmap')
    expect(heatmapHref({ year: 2025, sport: 'ride' })).toBe('/heatmap?year=2025&sport=ride')
    expect(view(new URL(heatmapHref({ year: 2025, sport: 'ride' }), 'https://example.invalid').search))
      .toEqual({ year: 2025, sport: 'ride' })
  })
  it('lists the years from the first workout\'s to the last one\'s, newest first', () => {
    expect(yearsOf('2024-05-01', '2026-03-02')).toEqual([2026, 2025, 2024])
    expect(yearsOf('2026-01-01', '2026-12-31')).toEqual([2026])
    expect(yearsOf(null, null)).toEqual([])
  })
})

describe('the heatmap\'s poll', () => {
  // Review of 7c, S4: a year is hundreds of kilobytes, asked again through a whole first recompute: the stalled
  // pace, half a minute, always (the frame's freshness answer, asked every 5 s, brings the line sooner).
  it('asks again only while a line of the year is pending, every half minute: never when one is missing', () => {
    expect(HEATMAP_POLL_MS).toBe(POLL_STALLED_MS)
    expect(POLL_STALLED_MS).toBe(30_000)
    expect(heatmapPollInterval(answer(true))).toBe(POLL_STALLED_MS)
    expect(heatmapPollInterval(answer(false, true))).toBe(false)
    expect(heatmapPollInterval(answer(false))).toBe(false)
    expect(heatmapPollInterval(undefined)).toBe(false)
  })
})
