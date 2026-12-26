// The records page's address (step 7c, phase B): the sport, the year and the period in the address, read and
// written back; how many periods of totals are asked for.
import { describe, expect, it } from 'vitest'
import openapi from '../../../web/openapi.json'
import { SPORTS } from '../sport'
import {
  BACK_MAX, DEFAULT_PERIOD, PERIODS, RECENT_PERIODS, TOTALS_MAX, checkShown, periodCount, recordsHref, totalsPages, viewOf,
  type RecordsCheck,
} from './records'

const view = (query: string) => viewOf(new URLSearchParams(query))

describe('the records page\'s address', () => {
  it('reads the sport, the year and the period, and anything else as the default', () => {
    expect(view('sport=run&year=2026&period=week')).toEqual({ sport: 'run', year: 2026, period: 'week', back: 0 })
    expect(view('')).toEqual({ sport: null, year: null, period: DEFAULT_PERIOD, back: 0 })
    for (const wrong of ['sport=yoga', 'sport=sport:run', 'sport=constructor', 'sport=__proto__', 'year=1899',
      'year=9999', 'year=26', 'year=2026.0', 'year=MARKER', 'period=decade', 'period=', 'back=0', 'back=-1', 'back=1.5', 'back=MARKER', `back=${BACK_MAX + 1}`]) {
      const found = view(wrong)
      expect(found).toEqual({ sport: null, year: null, period: DEFAULT_PERIOD, back: 0 })
    }
    expect(view('year=1900').year).toBe(1900)
    expect(view('year=9998').year).toBe(9998)
  })
  it('writes absolute addresses, the defaults left out, that read back the same', () => {
    expect(recordsHref({ sport: null, year: null, period: DEFAULT_PERIOD, back: 0 })).toBe('/records')
    expect(recordsHref({ sport: 'run', year: 2026, period: 'week', back: 0 })).toBe('/records?sport=run&year=2026&period=week')
    for (const sport of Object.keys(SPORTS)) {
      for (const { key } of PERIODS) {
        const written = { sport: sport as never, year: 2025, period: key, back: key === 'year' ? 0 : 3 }
        expect(view(new URL(recordsHref(written), 'https://example.invalid').search)).toEqual(written)
      }
    }
  })
  it('names the server\'s periods', () => {
    expect(PERIODS.map((p) => p.key)).toEqual(openapi.components.schemas.TotalsPeriod.enum)
  })
})

describe('how many periods of totals', () => {
  it('are the last weeks or months, or every year from the first workout\'s', () => {
    expect(periodCount('week', '2026-03-02', '2020-05-01')).toBe(RECENT_PERIODS)
    expect(periodCount('month', '2026-03-02', null)).toBe(RECENT_PERIODS)
    expect(periodCount('year', '2026-03-02', '2020-05-01')).toBe(7)
    expect(periodCount('year', '2026-03-02', '2026-01-01')).toBe(1)
    expect(periodCount('year', '2026-03-02', null)).toBe(1)
    expect(periodCount('year', '2026-03-02', '0100-01-01')).toBe(TOTALS_MAX)
  })
})

describe('the totals paged back (page fixes, S5)', () => {
  const view_ = (period: 'week' | 'month' | 'year', back: number) => ({ sport: null, year: null, period, back })

  it('keeps the page in the address, never for the years', () => {
    expect(recordsHref(view_('week', 2))).toBe('/records?period=week&back=2')
    expect(view('period=week&back=2')).toEqual(view_('week', 2))
    expect(view('period=year&back=2').back).toBe(0)
    expect(view(`back=${BACK_MAX}`).back).toBe(BACK_MAX)
    const skip = openapi.paths['/api/v1/totals'].get.parameters.find((p) => p.name === 'skip')
    expect(BACK_MAX * RECENT_PERIODS).toBeLessThanOrEqual(skip?.schema.maximum ?? 0)
  })

  it('goes back 12 at a time until the first workout\'s week or month is shown, and forward again', () => {
    const first = '2024-05-06'
    expect(totalsPages(view_('week', 0), '2026-01-05', first)).toEqual({ later: null, earlier: '/records?period=week&back=1' })
    expect(totalsPages(view_('week', 1), '2025-10-13', first)).toEqual({ later: '/records?period=week', earlier: '/records?period=week&back=2' })
    // The oldest week shown holds the first workout (or starts on it): the end.
    expect(totalsPages(view_('week', 2), '2024-05-06', first)).toEqual({ later: '/records?period=week&back=1', earlier: null })
    expect(totalsPages(view_('month', 1), '2024-05-01', first)?.earlier).toBeNull()
    expect(totalsPages(view_('month', 0), '2026-01-01', '2026-01-20')).toBeNull() // one page holds it all
    expect(totalsPages(view_('week', BACK_MAX), '2010-01-04', '1990-01-01')?.earlier).toBeNull()
    expect(totalsPages(view_('year', 0), '2024-01-01', first)).toBeNull()
    expect(totalsPages(view_('week', 0), '2026-01-05', null)).toBeNull()
  })
})

describe('the check of the records, by sport (page fixes, C1)', () => {
  const left = (workout_id: number, sport: string) => ({ workout_id, sport, day: '2026-01-05' })
  const found = {
    sports: ['swim'], suspects: [{ workout_id: 1, sport: 'swim', day: '2026-01-05', reasons: [], records: [] }],
    left_out: [left(2, 'run'), left(3, 'swim')], pending: false, outdated: false,
  } as unknown as RecordsCheck
  const ids = (sport: Parameters<typeof checkShown>[1]) => {
    const shown = checkShown(found, sport)
    return shown === null ? null : [shown.checked, shown.suspects.map((s) => s.workout_id), shown.left_out.map((w) => w.workout_id)]
  }

  it('lists a left-out workout under its own sport, also one that isn\'t checked', () => {
    expect(ids(null)).toEqual([true, [1], [2, 3]])
    expect(ids('swim')).toEqual([true, [1], [3]])
    expect(ids('run')).toEqual([false, [], [2]])
    expect(ids('ride')).toBeNull()
    expect(checkShown({ ...found, suspects: [], left_out: [] }, null)).toBeNull()
  })
})
