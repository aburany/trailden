import { describe, expect, it } from 'vitest'
import { MEASURES, bestText, eddingtonText, goalText, milestonesOf, missingText, nextText, reachedText, shownOf, type BestPeriods, type MilestoneLadder, type SportMilestones } from './milestones'

const step = { goal: 10, name: null, day: '2026-01-05', workout_id: 1 }
const ladder = (measure: MilestoneLadder['measure'], steps = [step]): MilestoneLadder =>
  ({ measure, total: 12, steps, next: { goal: 25, name: null, missing: 13 } })
const best: BestPeriods = {
  measure: 'distance', month: { first_day: '2024-06-01', value: 312_440 }, year: { first_day: '2023-01-01', value: 2_140_000 },
  this_month: { first_day: '2026-12-01', value: 41_000 }, this_year: { first_day: '2026-01-01', value: 1_204_500 },
}
const sport = (change: Partial<SportMilestones> = {}): SportMilestones => ({
  sport: 'run', ladders: [ladder('workouts')], eddington: { number: 5, unit_m: 1000, days_missing: 2 }, best, ...change,
})

describe('a step', () => {
  it('is a round number in its unit, a named one with its name', () => {
    expect(goalText('workouts', 1000, null)).toBe('1,000')
    expect(goalText('distance', 2_500_000, null)).toBe('2,500 km')
    expect(goalText('climb', 10_000, null)).toBe('10,000 m')
    expect(goalText('climb', 8849, 'everest')).toBe('8,849 m, the height of Everest')
    expect(goalText('moving_time', 250 * 3600, null)).toBe('250 h')
    expect(Object.values(MEASURES)).toEqual(['Workouts', 'Distance', 'Climb', 'Moving time', 'Explored squares'])
  })

  it('is something done on Home', () => {
    expect(reachedText('workouts', 1000, null)).toBe('1,000 workouts')
    expect(reachedText('distance', 2_500_000, null)).toBe('2,500 km')
    expect(reachedText('climb', 8849, 'everest')).toBe('8,849 m climbed, the height of Everest')
    expect(reachedText('moving_time', 250 * 3600, null)).toBe('250 h of moving time')
  })

  it('is a count of squares', () => {
    expect(goalText('squares', 2500, null)).toBe('2,500')
    expect(reachedText('squares', 500, null)).toBe('500 squares explored')
  })
  it('says what is missing to the next one, never nothing', () => {
    expect(missingText('workouts', 1768)).toBe('1,768')
    expect(missingText('distance', 1_312_345)).toBe('1,312.4 km')
    expect(missingText('distance', 1000)).toBe('1.0 km')
    expect(missingText('distance', 999.2)).toBe('1,000 m')
    expect(missingText('distance', 0.01)).toBe('1 m')
    expect(missingText('climb', 448.2)).toBe('449 m')
    expect(missingText('moving_time', 12 * 3600 + 5)).toBe('13 h')
    expect(missingText('moving_time', 59)).toBe('1 min')
    expect(nextText({ ...ladder('climb'), next: { goal: 8849, name: 'everest', missing: 449 } }))
      .toBe('Next: 8,849 m, the height of Everest, 449 m to go')
    expect(nextText({ ...ladder('workouts'), next: { goal: 2500, name: null, missing: 768 } })).toBe('Next: 2,500 workouts, 768 to go')
    expect(nextText({ ...ladder('climb'), next: null })).toBeNull()
  })
})

describe('the Eddington number', () => {
  it('is explained in one plain sentence, and what the next one takes', () => {
    expect(eddingtonText({ number: 41, unit_m: 1000, days_missing: 3 }))
      .toBe('41 days with at least 41 km each. 3 more days of 42 km or more make it 42.')
    expect(eddingtonText({ number: 23, unit_m: 100, days_missing: 1 }))
      .toBe('23 days with at least 2,300 m each. One more day of 2,400 m or more makes it 24.')
  })
})

describe('the best month and year', () => {
  it('stand next to this one', () => {
    expect(bestText(best, 'month')).toEqual({ when: 'June 2024', value: '312.4 km', now: 'This month: 41.0 km' })
    expect(bestText(best, 'year')).toEqual({ when: '2023', value: '2,140.0 km', now: 'This year: 1,204.5 km' })
    expect(bestText({ ...best, this_month: { first_day: '2026-12-01', value: 0 } }, 'month').now).toBe('This month: nothing yet')
    expect(bestText({ ...best, this_month: best.month }, 'month').now).toBe('It is this month')
    expect(bestText({ ...best, measure: 'moving_time' }, 'month').value).toBe('86:47:20')
  })
})

describe('what a sport shows', () => {
  it('leaves out a measure without a step, and an Eddington number that says nothing', () => {
    const shown = shownOf(sport({ ladders: [ladder('workouts'), ladder('distance', [])], eddington: { number: 1, unit_m: 1000, days_missing: 2 } }))
    expect(shown.ladders.map((one) => one.measure)).toEqual(['workouts'])
    expect([shown.waiting, shown.eddington, shown.best]).toEqual([null, null, best])
    expect(shownOf(sport()).eddington?.number).toBe(5)
  })

  it('is one line for a sport with a few workouts', () => {
    const few = shownOf(sport({ ladders: [ladder('workouts', []), ladder('distance', [])] }))
    expect(few).toEqual({ ladders: [], waiting: ladder('workouts', []), eddington: null, best: null })
  })

  it('follows the page\'s sport', () => {
    const all = [sport({ sport: null }), sport(), sport({ sport: 'swim' })]
    expect(milestonesOf(all, null)).toEqual(all)
    expect(milestonesOf(all, 'swim')).toEqual([all[2]])
    expect(milestonesOf(all, 'ski')).toEqual([])
  })
})
