// The form chart's lines (step 7c): split where the numbers settle, the day under a click, a step to the next day.
import { describe, expect, it } from 'vitest'
import { dayToUtcMs } from '../format/units'
import { buildingUp, dayAt, modelSettledFrom, pairs, splitSettled, stepDay } from './fitnessSeries'

const days = ['2026-03-01', '2026-03-02', '2026-03-03', '2026-03-04']
const values = [1, 2, null, 4]
const x = (day: string) => dayToUtcMs(day)

describe('a line still building up', () => {
  it('is drawn apart until the day it settles, and meets the settled part there', () => {
    const { building, settled } = splitSettled(days, values, '2026-03-02')
    expect(building).toEqual([[x('2026-03-01'), 1], [x('2026-03-02'), 2]])
    expect(settled).toEqual([[x('2026-03-02'), 2], [x('2026-03-03'), null], [x('2026-03-04'), 4]])
  })
  it('is all of it when nothing has settled, and none of it when all has', () => {
    expect(splitSettled(days, values, null)).toEqual({ building: pairs(days, values), settled: [] })
    expect(splitSettled(days, values, '2026-04-01')).toEqual({ building: pairs(days, values), settled: [] })
    expect(splitSettled(days, values, '2026-03-01')).toEqual({ building: [], settled: pairs(days, values) })
    expect(splitSettled(days, values, '2026-02-01')).toEqual({ building: [], settled: pairs(days, values) })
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
