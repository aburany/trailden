// The form chart's address and ranges (step 7c): the sport and the range in the address, the days of a range
// from the server's today and first workout day (calendar arithmetic only: TZ=Pacific/Kiritimati here).
import { describe, expect, it } from 'vitest'
import { daysFromTo } from '../format/units'
import { SPORTS } from '../sport'
import {
  ALL, DEFAULT_RANGE, RANGE_DAYS_MAX, USUAL_WHY, fitnessHref, floorText, rangeKey, rangeOf, scopeOf, sportOf,
} from './fitness'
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
  it('says the server\'s floor under which a sport has no form, never a number of its own (review of 7c, C6)', () => {
    expect(USUAL_WHY.not_enough_fitness(2.5)).toContain('under 2.5)')
    expect(USUAL_WHY.not_enough_fitness(5)).toContain('under 5)')
    expect(floorText(7)).toBe('7')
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
    expect(rangeOf('3m', today, '2020-01-01', '2026-02-27')).toEqual({ first: '2025-12-02', last: today, capped: false })
    expect(daysFromTo('2025-12-02', today)).toBe(91)
    expect(rangeOf('1y', today, '2020-01-01', today)).toEqual({ first: '2025-03-03', last: today, capped: false })
    expect(daysFromTo('2025-03-03', today)).toBe(365)
  })
  it('is everything from the first workout, at most what the server answers', () => {
    expect(rangeOf('all', today, '2024-02-29', today)).toEqual({ first: '2024-02-29', last: today, capped: false })
    expect(rangeOf('all', today, null, null)).toEqual({ first: today, last: today, capped: false })
    const longest = rangeOf('all', today, '1990-01-01', today)
    expect(longest.capped).toBe(true)
    expect(daysFromTo(longest.first, longest.last)).toBe(RANGE_DAYS_MAX)
    const exactly = rangeOf('all', today, longest.first, today)
    expect(exactly).toEqual({ ...longest, capped: false })
  })
  // Review of 7c, C2: on a trip east a workout's local day can be home's tomorrow (the server's days, `me`); a
  // range that ended on today left it off the chart until home's midnight.
  it('ends on the last workout\'s day when that is after today (a trip east)', () => {
    const tomorrow = '2026-03-03'
    expect(rangeOf('3m', today, '2020-01-01', tomorrow)).toEqual({ first: '2025-12-03', last: tomorrow, capped: false })
    expect(daysFromTo('2025-12-03', tomorrow)).toBe(91)
    expect(rangeOf('1y', today, '2020-01-01', tomorrow).last).toBe(tomorrow)
    expect(rangeOf('all', today, '2024-02-29', tomorrow)).toEqual({ first: '2024-02-29', last: tomorrow, capped: false })
    // The only workout, done tomorrow's local day: the range is that day (it used to be today alone: no number).
    expect(rangeOf('all', today, tomorrow, tomorrow)).toEqual({ first: tomorrow, last: tomorrow, capped: false })
    const longest = rangeOf('all', today, '1990-01-01', tomorrow)
    expect([longest.last, longest.capped, daysFromTo(longest.first, longest.last)]).toEqual([tomorrow, true, RANGE_DAYS_MAX])
  })
})
