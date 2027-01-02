// The heatmap's address and poll (step 7c, phase C): the year and the sport in the address, nothing else read from
// it; asked again only while a line is pending.
import { describe, expect, it } from 'vitest'
import { BIG, POLL_STALLED_MS } from './freshness'
import {
  ALL_YEARS, HEATMAP_ALL_POLL_MS, HEATMAP_POLL_MS, detailBody, detailIsFor, heatmapCall, heatmapHref, heatmapPollInterval, heatmapQuery,
  startYear, viewOf, yearsOf,
  type Heatmap, type HeatmapDetail,
} from './heatmap'

const view = (query: string) => viewOf(new URLSearchParams(query))
const answer = (pending: boolean, missing = false): Heatmap => ({
  year: 2026, sport: null, lines: [], points: 0, capped: false, pending, missing, outdated: false,
})

describe('the heatmap\'s address', () => {
  it('reads a year and a sport, nothing else', () => {
    expect(view('year=2026&sport=run')).toEqual({ year: 2026, sport: 'run', show: 'lines' })
    expect(view('')).toEqual({ year: null, sport: null, show: 'lines' })
    for (const wrong of ['show=', 'show=Explored', 'show=squares', 'year=1899', 'year=9999', 'year=26', 'year=2026.5', 'sport=flying', 'sport=__proto__',
      'south=10&west=20&north=11&east=21', 'zoom=12&center=1,2']) {
      expect(view(wrong)).toEqual({ year: null, sport: null, show: 'lines' })
    }
  })
  it('writes a year and a sport, and never more', () => {
    expect(heatmapHref({ year: null, sport: null, show: 'lines' })).toBe('/heatmap')
    expect(heatmapHref({ year: 2025, sport: 'ride', show: 'lines' })).toBe('/heatmap?year=2025&sport=ride')
    expect(view(new URL(heatmapHref({ year: 2025, sport: 'ride', show: 'lines' }), 'https://example.invalid').search))
      .toEqual({ year: 2025, sport: 'ride', show: 'lines' })
  })
  it('reads and writes "All years" as year=all (heatmap round 2): no year stays the page\'s default', () => {
    expect(ALL_YEARS).toBe('all')
    expect(view('year=all')).toEqual({ year: 'all', sport: null, show: 'lines' })
    expect(view('year=all&sport=run')).toEqual({ year: 'all', sport: 'run', show: 'lines' })
    for (const wrong of ['year=All', 'year=alls', 'year=']) expect(view(wrong)).toEqual({ year: null, sport: null, show: 'lines' })
    expect(heatmapHref({ year: 'all', sport: null, show: 'lines' })).toBe('/heatmap?year=all')
    expect(heatmapHref({ year: 'all', sport: 'ride', show: 'lines' })).toBe('/heatmap?year=all&sport=ride')
    expect(view(new URL(heatmapHref({ year: 'all', sport: 'ride', show: 'lines' }), 'https://example.invalid').search))
      .toEqual({ year: 'all', sport: 'ride', show: 'lines' })
  })
  it('says when the squares are shown, beside the year and the sport', () => {
    expect(view('show=explored&year=2026&sport=run')).toEqual({ year: 2026, sport: 'run', show: 'explored' })
    expect(heatmapHref({ year: null, sport: null, show: 'explored' })).toBe('/heatmap?show=explored')
    expect(heatmapHref({ year: 'all', sport: 'ride', show: 'explored' })).toBe('/heatmap?year=all&sport=ride&show=explored')
  })
  it('asks the server for a year, or for every year with no year at all', () => {
    expect(heatmapCall(2026)).toBe('/api/v1/heatmap?year=2026')
    expect(heatmapCall('all')).toBe('/api/v1/heatmap')
  })
  it('lists the years from the first workout\'s to the last one\'s, newest first', () => {
    expect(yearsOf('2024-05-01', '2026-03-02')).toEqual([2026, 2025, 2024])
    expect(yearsOf('2026-01-01', '2026-12-31')).toEqual([2026])
    expect(yearsOf(null, null)).toEqual([])
  })

  it('opens on the year of the last line, not of the last workout', () => {
    expect(startYear('2026-12-28', '2027-01-02')).toBe(2026)
    expect(startYear('2027-01-05', '2027-01-06')).toBe(2027)
    expect(startYear(null, '2027-01-02')).toBe(2027)
    expect(startYear(null, null)).toBe(null)
  })
})

describe('the heatmap\'s poll', () => {
  // Review of 7c, S4: a year is hundreds of kilobytes, asked again through a whole first recompute: the stalled
  // pace, half a minute, always (the frame's freshness answer, asked every 5 s, brings the line sooner).
  it('asks again only while a line of the year is pending, every half minute: never when one is missing', () => {
    expect(HEATMAP_POLL_MS).toBe(POLL_STALLED_MS)
    expect(POLL_STALLED_MS).toBe(30_000)
    expect(heatmapPollInterval(answer(true), 2026)).toBe(POLL_STALLED_MS)
    expect(heatmapPollInterval(answer(false, true), 2026)).toBe(false)
    expect(heatmapPollInterval(answer(false), 'all')).toBe(false)
    expect(heatmapPollInterval(undefined, 2026)).toBe(false)
  })
  it('asks for all years only every five minutes', () => {
    expect(HEATMAP_ALL_POLL_MS).toBe(300_000)
    expect(heatmapPollInterval(answer(true), 'all')).toBe(HEATMAP_ALL_POLL_MS)
    expect(heatmapQuery('all').meta).toEqual({ [BIG]: true }) // the frame leaves it out while something is pending
    expect(heatmapQuery(2026).meta).toEqual({ [BIG]: false })
  })
})

// Heatmap round 2: the detailed lines' call (made-up boxes at sea).
describe('the detailed lines\' call', () => {
  const box = { south: 10, west: -30, north: 10.05, east: -29.9 }
  it('sends the box, the year (null for every year) and the sport in its body, nothing else', () => {
    expect(detailBody({ year: 2026, sport: 'run', box })).toEqual({ ...box, year: 2026, sport: 'run' })
    expect(detailBody({ year: ALL_YEARS, sport: null, box })).toEqual({ ...box, year: null, sport: null })
  })
  it('draws an answer only for the year and the sport shown', () => {
    const answer = (year: number | null, sport: 'run' | null): HeatmapDetail => ({
      year, sport, box: { south: 9.99, west: -30.03, north: 10.06, east: -29.87 }, lines: [], points: 0, capped: false,
    })
    expect(detailIsFor(answer(2026, null), 2026, null)).toBe(true)
    expect(detailIsFor(answer(null, 'run'), ALL_YEARS, 'run')).toBe(true)
    expect(detailIsFor(answer(2025, null), 2026, null)).toBe(false)
    expect(detailIsFor(answer(null, null), 2026, null)).toBe(false)
    expect(detailIsFor(answer(2026, 'run'), 2026, null)).toBe(false)
    expect(detailIsFor(undefined, 2026, null)).toBe(false)
  })
})
