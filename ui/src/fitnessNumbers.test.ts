// The day's numbers, as Home and the Fitness page both say them.
import { describe, expect, it } from 'vitest'
import { fitnessStats, formText } from './fitnessNumbers'

describe('a day\'s fitness numbers', () => {
  it('are fitness, fatigue and form, and say what the form is made from (report B, B4)', () => {
    const all = fitnessStats({ unit: 'points', fitness: 62.46, fatigue: 70.05, form: -7.6, formFrom: 'yesterday' })
    expect(all.map((s) => [s.name, s.value, s.note])).toEqual([
      ['Fitness', '62.5', undefined], ['Fatigue', '70.1', undefined], ['Form', '-7.6', 'from yesterday\u2019s numbers']])
  })
  it('have a usual level for one sport only: for all together it is always 0', () => {
    const sport = { unit: 'percent', fitness: 30, fatigue: 40, formFrom: 'the day before' } as const
    expect(fitnessStats({ ...sport, form: null, usual: null }).map((s) => s.value)).toEqual(['30.0', '40.0', 'none', 'none'])
    expect(fitnessStats({ ...sport, form: null, usual: null })[2].note).toBeUndefined()
    expect(fitnessStats({ ...sport, form: -20, usual: -28 }).at(-1)?.value).toBe('-28.0 %')
  })
  it('give a form its sign', () => {
    expect([10.31, 0.06, 0.04, 0, -0.04, -3, null].map((value) => formText('points', value))).toEqual(
      ['+10.3', '+0.1', '0.0', '0.0', '-0.0', '-3.0', '\u2013'])
    expect(formText('percent', 1234.5)).toBe('+1,234.5 %')
  })
})
