// The form chart's lines (step 7c): split where the numbers settle, the day under a click, a step to the next day.
import { describe, expect, it } from 'vitest'
import { addDays, dayToUtcMs } from '../format/units'
import {
  buildingUp, dayAt, formAxis, isWeekly, modelSettledFrom, niceStep, pairs, pointsOf, splitSettled, stepDay,
} from './fitnessSeries'

const days = ['2026-03-01', '2026-03-02', '2026-03-03', '2026-03-04']
const values = [1, 2, null, 4]
const x = (day: string) => dayToUtcMs(day)

const xs = days.map(x)
const none = { fitness: [], fatigue: [], form: [], usual: null }

describe('a line still building up', () => {
  it('is drawn apart until the point it settles, and meets the settled part there', () => {
    const { building, settled } = splitSettled(xs, values, 1)
    expect(building).toEqual([[x('2026-03-01'), 1], [x('2026-03-02'), 2]])
    expect(settled).toEqual([[x('2026-03-02'), 2], [x('2026-03-03'), null], [x('2026-03-04'), 4]])
  })
  it('is all of it when nothing has settled, and none of it when all has', () => {
    const at = (day: string | null) => splitSettled(xs, values, pointsOf(days, none, day, false).settled)
    expect(at(null)).toEqual({ building: pairs(xs, values), settled: [] })
    expect(at('2026-04-01')).toEqual({ building: pairs(xs, values), settled: [] })
    expect(at('2026-03-01')).toEqual({ building: [], settled: pairs(xs, values) })
    expect(at('2026-02-01')).toEqual({ building: [], settled: pairs(xs, values) })
  })
  it('ends on the day the model settles: the form\'s, else the day after the fitness settles', () => {
    expect(modelSettledFrom({ fitness: '2026-03-01', form: '2026-03-02' })).toBe('2026-03-02')
    expect(modelSettledFrom({ fitness: '2026-03-01', form: null })).toBe('2026-03-02') // a sport with no form
    expect(modelSettledFrom({ fitness: null, form: null })).toBeNull()
  })
  it('is said from the first day shown to the day it settles', () => {
    expect(buildingUp(days, '2026-03-03')).toEqual({ first: '2026-03-01', until: '2026-03-03' })
    expect(buildingUp(days, null)).toEqual({ first: '2026-03-01', until: null })
    expect(buildingUp(days, '2026-03-01')).toBeNull()
    expect(buildingUp([], null)).toBeNull()
  })
})

// Report B, B9: five years of fatigue were a solid red band.
describe('the points of the chart', () => {
  const many = Array.from({ length: 16 }, (_, i) => addDays('2026-03-05', i)) // a Thursday, to Friday 20 March
  const lines = { fitness: many.map((_, i) => i), fatigue: many.map(() => 7), form: many.map((_, i) => (i === 0 ? null : -i)), usual: null }

  it('are the days, while there is a pixel for each', () => {
    const points = pointsOf(many, lines, '2026-03-10', false)
    expect([points.first, points.last, points.fitness]).toEqual([many, many, lines.fitness])
    expect(many[points.settled]).toBe('2026-03-10')
    expect(isWeekly(365, { start: 0, end: 100 }, 868)).toBe(false)
    expect(isWeekly(1826, { start: 0, end: 100 }, 868)).toBe(true)
    expect(isWeekly(1826, { start: 60, end: 80 }, 868)).toBe(false) // zoomed in
    expect(isWeekly(1826, { start: 0, end: 100 }, 0)).toBe(false) // not laid out yet
  })
  it('are the weeks\' averages else, each on its own days, and no day is lost', () => {
    const points = pointsOf(many, lines, null, true)
    expect(points.first).toEqual(['2026-03-05', '2026-03-09', '2026-03-16'])
    expect(points.last).toEqual(['2026-03-08', '2026-03-15', '2026-03-20'])
    expect(points.fitness).toEqual([1.5, 7, 13])
    expect(points.fatigue).toEqual([7, 7, 7])
    expect(points.form[0]).toBe(-2) // the day without a form counts in no average
    expect(points.xs[1]).toBe(x('2026-03-12')) // in the middle of its week
    expect(points.settled).toBe(3) // none has
  })
  it('never average a settled day with one still building up', () => {
    const points = pointsOf(many, lines, '2026-03-11', true)
    expect(points.first).toEqual(['2026-03-05', '2026-03-09', '2026-03-11', '2026-03-16'])
    expect(points.first[points.settled]).toBe('2026-03-11')
    expect(points.fitness).toEqual([1.5, 4.5, 8, 13])
  })
})

describe('a day of the chart', () => {
  it('is the nearest day under the pointer, or none outside the days shown', () => {
    expect(dayAt(days, x('2026-03-02'))).toBe('2026-03-02')
    expect(dayAt(days, x('2026-03-02') + 11 * 3_600_000)).toBe('2026-03-02')
    expect(dayAt(days, x('2026-03-02') + 13 * 3_600_000)).toBe('2026-03-03')
    expect(dayAt(days, x('2026-02-27'))).toBeNull()
    expect(dayAt(days, x('2026-03-09'))).toBeNull()
    expect(dayAt(days, Number.NaN)).toBeNull()
    expect(dayAt([], x('2026-03-02'))).toBeNull()
  })
  it('steps to the day before or after among the days shown', () => {
    expect(stepDay(days, '2026-03-02', 1)).toBe('2026-03-03')
    expect(stepDay(days, '2026-03-02', -1)).toBe('2026-03-01')
    expect(stepDay(days, '2026-03-01', -1)).toBeNull()
    expect(stepDay(days, '2026-03-04', 1)).toBeNull()
    expect(stepDay(days, '2026-05-01', 1)).toBeNull()
  })
})

// Review of 7c, S3: over "Everything" a sport's first weeks (down to about -600 %) set the form axis, and every
// settled day was a thin stripe in it.
describe('the form axis', () => {
  // A made-up sport: 126 days building up from -600 % to -40 %, then 400 settled days between -32 % and -20 %, and
  // its usual level near -28 %.
  const first = '2024-01-01'
  const n = 526
  const days = Array.from({ length: n }, (_, i) => addDays(first, i))
  const settles = addDays(first, 126)
  const form = days.map((_, i) => (i < 126 ? -600 + (560 * i) / 125 : -26 + 6 * Math.sin(i / 9)))
  const usual = days.map((_, i) => (i < 126 ? null : -28 + Math.sin(i / 50)))

  it('runs over the settled values with room to spare, on round lines', () => {
    const axis = formAxis(days, form, usual, settles, false)
    expect(axis).not.toBeNull()
    if (axis === null) return
    const settled = [...form.slice(126), ...usual.slice(126)] as number[]
    const low = Math.min(...settled)
    const high = Math.max(...settled)
    expect(axis.min < low && axis.max > high).toBe(true) // every settled value, with room
    expect(axis.max - axis.min).toBeLessThan(3 * (high - low)) // not the start-up's -600
    expect(Number.isInteger(Math.round(axis.min / axis.step * 1e6) / 1e6)).toBe(true)
    expect(Number.isInteger(Math.round(axis.max / axis.step * 1e6) / 1e6)).toBe(true)
    // The start-up values beyond it are cut off: counted for the page to say.
    expect(axis.clipped).toBe(form.slice(0, 126).filter((value) => value < axis.min || value > axis.max).length)
    expect(axis.clipped).toBeGreaterThan(100)
  })
  it('holds the classic number\'s usual level, 0, and a usual level above the form', () => {
    const points = days.map((_, i) => (i < 126 ? -60 + i / 3 : 10 + 4 * Math.sin(i / 9)))
    const axis = formAxis(days, points, null, settles, true)
    expect(axis !== null && axis.min <= 0 && axis.max >= 14).toBe(true)
    const high = usual.map((value) => (value === null ? null : 40))
    const over = formAxis(days, form, high, settles, false)
    expect(over !== null && over.max >= 40).toBe(true)
  })
  it('follows the values shown while everything shown is still building up', () => {
    expect(formAxis(days.slice(0, 100), form.slice(0, 100), usual.slice(0, 100), null, false)).toBeNull()
    expect(formAxis(days.slice(0, 100), form.slice(0, 100), usual.slice(0, 100), settles, false)).toBeNull()
    // A range that starts after the start-up: nothing is clipped.
    const later = formAxis(days.slice(300), form.slice(300), usual.slice(300), days[300], false)
    expect(later !== null && later.clipped === 0).toBe(true)
  })
  it('keeps a flat line off the edges, and a sport without a form on its settled days follows the values', () => {
    const flat = formAxis(days, days.map(() => -20), null, settles, false)
    expect(flat !== null && flat.min < -20 && flat.max > -20).toBe(true)
    expect(formAxis(days, days.map((_, i) => (i < 126 ? -50 : null)), usual, settles, false)).toBeNull()
  })
  it('steps on 1, 2 or 5 times a power of ten', () => {
    expect([niceStep(0.7), niceStep(1), niceStep(1.2), niceStep(3), niceStep(7), niceStep(12), niceStep(45)])
      .toEqual([1, 1, 2, 5, 10, 20, 50])
    expect(niceStep(0)).toBe(1)
  })
})
