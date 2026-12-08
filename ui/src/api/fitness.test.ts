// The form chart's address and ranges (step 7c): the sport and the range in the address, the days of a range
// from the server's today and first workout day (calendar arithmetic only: TZ=Pacific/Kiritimati here).
import { describe, expect, it } from 'vitest'
import { daysFromTo } from '../format/units'
import { SPORTS } from '../sport'
import { ALL, DEFAULT_RANGE, RANGE_DAYS_MAX, USUAL_WHY, fitnessHref, rangeKey, rangeOf, scopeOf, sportOf } from './fitness'
import openapi from '../../../web/openapi.json'

describe('the form chart\'s address', () => {
  it('reads the sport and the range, and anything else as the default', () => {
    expect(scopeOf('run')).toBe('sport:run')
    expect(scopeOf('walk_hike')).toBe('sport:walk_hike')
    for (const wrong of [null, '', 'all', 'sport:run', 'flying', 'constructor', '__proto__', 'Run']) {
      expect(scopeOf(wrong)).toBe(ALL)
    }
    expect(rangeKey('3m')).toBe('3m')
    expect(rangeKey('all')).toBe('all')
    expect(rangeKey(null)).toBe(DEFAULT_RANGE)
    expect(rangeKey('10y')).toBe(DEFAULT_RANGE)
  })
  it('writes absolute addresses, the defaults left out, that read back the same', () => {
    expect(fitnessHref(ALL, DEFAULT_RANGE)).toBe('/fitness')
    expect(fitnessHref('sport:run', '3m')).toBe('/fitness?sport=run&range=3m')
    expect(fitnessHref('sport:ride', DEFAULT_RANGE)).toBe('/fitness?sport=ride')
    for (const sport of Object.keys(SPORTS)) {
      const href = new URL(fitnessHref(`sport:${sport}` as never, 'all'), 'https://example.invalid')
      expect(scopeOf(href.searchParams.get('sport'))).toBe(`sport:${sport}`)
      expect(sportOf(`sport:${sport}` as never)).toBe(sport)
    }
    expect(sportOf(ALL)).toBeNull()
  })
  it('names the server\'s every scope and every code of no usual level', () => {
    const schemas = openapi.components.schemas
    expect(schemas.FitnessScope.enum).toEqual([ALL, ...Object.keys(SPORTS).map((sport) => `sport:${sport}`)])
    expect(Object.keys(USUAL_WHY).sort()).toEqual([...schemas.UsualReason.enum].sort())
  })
})

describe('the days of a range', () => {
  const today = '2026-03-02'
  it('ends on the server\'s today and counts it', () => {
    expect(rangeOf('3m', today, '2020-01-01')).toEqual({ first: '2025-12-02', last: today, capped: false })
    expect(daysFromTo('2025-12-02', today)).toBe(91)
    expect(rangeOf('1y', today, '2020-01-01')).toEqual({ first: '2025-03-03', last: today, capped: false })
    expect(daysFromTo('2025-03-03', today)).toBe(365)
  })
  it('is everything from the first workout, at most what the server answers', () => {
    expect(rangeOf('all', today, '2024-02-29')).toEqual({ first: '2024-02-29', last: today, capped: false })
    expect(rangeOf('all', today, null)).toEqual({ first: today, last: today, capped: false })
    expect(rangeOf('all', today, '2026-03-05')).toEqual({ first: today, last: today, capped: false })
    const longest = rangeOf('all', today, '1990-01-01')
    expect(longest.capped).toBe(true)
    expect(daysFromTo(longest.first, longest.last)).toBe(RANGE_DAYS_MAX)
    const exactly = rangeOf('all', today, longest.first)
    expect(exactly).toEqual({ ...longest, capped: false })
  })
})
