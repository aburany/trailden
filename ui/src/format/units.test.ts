// The tests run with TZ=Pacific/Kiritimati (UTC+14, package.json): a day read through a local Date would move.
import { describe, expect, it } from 'vitest'
import {
  NONE, addDays, dayOfMonth, dayToUtcMs, daysFromTo, duration, formatDay, formatMonth, isMonth, km, metres, pace, parseDay,
  percent, points, pointsOne, speed, utcMsToDay, wallClock,
} from './units'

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
    expect(pace(1.25, 100)).toBe('1:20 /100 m')
    expect(pace(500 / 115, 500)).toBe('1:55 /500 m')
    expect(pace(0, 100)).toBe(NONE)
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

describe('step 7a', () => {
  it('formats load points whole', () => {
    expect(points(63.6)).toBe('64')
    expect(points(1234.4)).toBe('1,234')
    expect(points(0)).toBe('0')
    for (const bad of [null, undefined, -1, Number.NaN]) expect(points(bad)).toBe(NONE)
  })
  it('reads a month and the day of the month from the server\'s text, never through a local Date', () => {
    expect(formatMonth('2026-11')).toBe('November 2026')
    expect(formatMonth('2026-01')).toBe('January 2026') // read in UTC: a local Date west of UTC would say
    expect(formatMonth('2025-12')).toBe('December 2025') // the month before for midnight of the 1st
    expect(dayOfMonth('2026-03-05')).toBe('5')
    expect(dayOfMonth('2026-03-31')).toBe('31')
    for (const good of ['2026-11', '1900-01', '9998-12']) expect(isMonth(good)).toBe(true)
    for (const bad of ['2026-13', '2026-1', '26-11', '2026-11-01', 'next', '', null, undefined]) {
      expect(isMonth(bad)).toBe(false)
    }
    expect(() => formatMonth('2026-13')).toThrow()
  })
})

describe('the form chart\'s days and numbers (step 7c)', () => {
  it('counts the days of a range, both ends included', () => {
    expect(daysFromTo('2026-03-01', '2026-03-01')).toBe(1)
    expect(daysFromTo('2026-02-28', '2026-03-01')).toBe(2)
    expect(daysFromTo('2024-02-28', '2024-03-01')).toBe(3) // a leap year
    expect(daysFromTo('2026-03-29', '2026-03-30')).toBe(2) // no zone's summer time in a calendar day
  })
  it('reads the nearest day of a chart\'s time axis, in UTC whatever the browser\'s zone', () => {
    expect(utcMsToDay(dayToUtcMs('2026-03-02'))).toBe('2026-03-02')
    expect(utcMsToDay(dayToUtcMs('2026-03-02') + 43_199_000)).toBe('2026-03-02')
    expect(utcMsToDay(dayToUtcMs('2026-03-02') - 43_199_000)).toBe('2026-03-02')
    expect(utcMsToDay(dayToUtcMs('2026-03-02') + 43_201_000)).toBe('2026-03-03')
  })
  it('formats points and percentages with one decimal', () => {
    expect(pointsOne(62.5)).toBe('62.5')
    expect(pointsOne(-3)).toBe('-3.0')
    expect(pointsOne(1234.56)).toBe('1,234.6')
    expect(percent(-28.0004)).toBe('-28.0 %')
    expect(percent(null)).toBe(NONE)
    expect(pointsOne(Number.NaN)).toBe(NONE)
  })
})
