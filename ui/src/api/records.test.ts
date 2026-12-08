// The records page's address (step 7c, phase B): the sport, the year and the period in the address, read and
// written back; how many periods of totals are asked for.
import { describe, expect, it } from 'vitest'
import openapi from '../../../web/openapi.json'
import { SPORTS } from '../sport'
import { DEFAULT_PERIOD, PERIODS, RECENT_PERIODS, TOTALS_MAX, periodCount, recordsHref, viewOf } from './records'

const view = (query: string) => viewOf(new URLSearchParams(query))

describe('the records page\'s address', () => {
  it('reads the sport, the year and the period, and anything else as the default', () => {
    expect(view('sport=run&year=2026&period=week')).toEqual({ sport: 'run', year: 2026, period: 'week' })
    expect(view('')).toEqual({ sport: null, year: null, period: DEFAULT_PERIOD })
    for (const wrong of ['sport=yoga', 'sport=sport:run', 'sport=constructor', 'sport=__proto__', 'year=1899',
      'year=9999', 'year=26', 'year=2026.0', 'year=MARKER', 'period=decade', 'period=']) {
      const found = view(wrong)
      expect(found).toEqual({ sport: null, year: null, period: DEFAULT_PERIOD })
    }
    expect(view('year=1900').year).toBe(1900)
    expect(view('year=9998').year).toBe(9998)
  })
  it('writes absolute addresses, the defaults left out, that read back the same', () => {
    expect(recordsHref({ sport: null, year: null, period: DEFAULT_PERIOD })).toBe('/records')
    expect(recordsHref({ sport: 'run', year: 2026, period: 'week' })).toBe('/records?sport=run&year=2026&period=week')
    for (const sport of Object.keys(SPORTS)) {
      for (const { key } of PERIODS) {
        const written = { sport: sport as never, year: 2025, period: key }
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
