import { describe, expect, it } from 'vitest'
import { fitnessStats } from './fitnessNumbers'

describe('a day\'s fitness numbers', () => {
  it('are named and rounded in one place', () => {
    expect(fitnessStats({ unit: 'points', fitness: 62.46, fatigue: 70.05, form: -7.6 }).map((s) => [s.name, s.value])).toEqual([
      ['Fitness', '62.5'], ['Fatigue', '70.1'], ['Form', '-7.6'], ['Usual level of form', '0']])
    expect(fitnessStats({ unit: 'percent', fitness: 30, fatigue: 40, form: null, usual: null }).map((s) => s.value)).toEqual(
      ['30.0', '40.0', 'none', 'none'])
    expect(fitnessStats({ unit: 'percent', fitness: 30, fatigue: 40, form: -20, usual: -28 }).at(-1)?.value).toBe('-28.0 %')
  })
})
