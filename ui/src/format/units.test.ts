// The tests run with TZ=Pacific/Kiritimati (UTC+14, package.json): a day read through a local Date would move.
import { describe, expect, it } from 'vitest'
import { NONE, addDays, dayToUtcMs, duration, formatDay, km, metres, pace, parseDay, speed, wallClock } from './units'

describe('distances', () => {
  it('formats kilometres and metres', () => {
    expect(km(10_000)).toBe('10.00 km')
    expect(km(1_234.5, 1)).toBe('1.2 km')
    expect(km(0)).toBe('0.00 km')
    expect(metres(1234.4)).toBe('1,234 m')
    expect(metres(0.6)).toBe('1 m')
  })
  it('says "none" for no number, never zero', () => {
    for (const value of [null, undefined, Number.NaN, Number.POSITIVE_INFINITY]) {
      expect(km(value)).toBe(NONE)
      expect(metres(value)).toBe(NONE)
    }
    expect(km(-1)).toBe(NONE)
  })
})

describe('times', () => {
  it('formats a duration as h:mm:ss, or m:ss under an hour', () => {
    expect(duration(3723)).toBe('1:02:03')
    expect(duration(2525)).toBe('42:05')
    expect(duration(59.6)).toBe('1:00')
    expect(duration(0)).toBe('0:00')
    expect(duration(36_000)).toBe('10:00:00')
    expect(duration(-1)).toBe(NONE)
    expect(duration(null)).toBe(NONE)
  })
  it('formats pace and speed from metres per second', () => {
    expect(pace(1000 / 275)).toBe('4:35 /km')
    expect(pace(1000 / 299.6)).toBe('5:00 /km') // rounded once, as a whole number of seconds
    expect(pace(0)).toBe(NONE)
    expect(pace(null)).toBe(NONE)
    expect(speed(7.9)).toBe('28.4 km/h')
    expect(speed(Number.NaN)).toBe(NONE)
  })
})

describe('days', () => {
  it('runs in a zone far from UTC, so a local Date would show', () => {
    expect(new Date(Date.UTC(2026, 2, 2)).getTimezoneOffset()).toBe(-14 * 60)
  })
  it('reads and formats the server day as a calendar date', () => {
    expect(parseDay('2026-03-02')).toEqual({ year: 2026, month: 3, day: 2 })
    expect(formatDay('2026-03-02')).toBe('Mon 2 Mar 2026')
    expect(formatDay('2026-12-31')).toBe('Thu 31 Dec 2026')
    expect(formatDay(null)).toBe(NONE)
    expect(dayToUtcMs('1970-01-02')).toBe(86_400_000)
  })
  it('steps days across month, year and summer-time ends', () => {
    expect(addDays('2026-02-28', 1)).toBe('2026-03-01')
    expect(addDays('2026-03-29', 1)).toBe('2026-03-30') // summer time starts in Europe that night
    expect(addDays('2026-12-31', 1)).toBe('2027-01-01')
    expect(addDays('2026-03-01', -1)).toBe('2026-02-28')
  })
  it('refuses what is not a day', () => {
    for (const bad of ['2026-02-30', '2026-3-2', '02/03/2026', '2026-03-02T00:00:00Z', '']) {
      expect(() => parseDay(bad)).toThrow('not a day')
    }
  })
  it('shows the athlete\'s clock from the local start, whatever the browser\'s zone', () => {
    expect(wallClock('2026-03-06T23:15:00-05:00')).toBe('23:15')
    expect(wallClock('2026-03-31T00:30:00+02:00')).toBe('00:30')
    expect(() => wallClock('23:15')).toThrow()
  })
})
