import { describe, expect, it } from 'vitest'
import type { Weight } from '../api/weight'
import { changeText, kilogramAxis, kilograms, rangeKey, shown, sinceText, typedKilograms } from './weightText'

const DATA: Weight = {
  today: '2026-12-20', days: ['2025-10-01', '2026-11-01', '2026-11-02', '2026-12-19'], kilograms: [75, 72.4, 72, 71.25],
  smoothed: [75, 72.4, 72.2, 71.25], line_starts: ['2025-10-01', '2026-11-01', '2026-12-19'], typed: [],
  four_weeks: null, a_year: null, unreadable: 0,
}

describe('the words of the page "Weight"', () => {
  it('says a change as more or less, never as good or bad', () => {
    expect(changeText({ since: '2026-11-22', kilograms: -1.49 })).toBe('1.5 kg less, smoothed')
    expect(changeText({ since: '2026-11-22', kilograms: 0.4 })).toBe('0.4 kg more, smoothed')
    expect(changeText({ since: '2026-11-22', kilograms: -0.04 })).toBe('The same, smoothed')
    expect(changeText(null)).toBe('No weight around then')
    expect([sinceText({ since: '2026-11-22', kilograms: 0.4 }), sinceText(null)]).toEqual(['since Sun 22 Nov 2026', null])
    expect(kilograms(71)).toBe('71.0 kg')
  })

  it('reads a typed weight with a point or a comma', () => {
    expect(['71.4', ' 71,4 ', '71', '71.425', ''].map(typedKilograms)).toEqual([71.4, 71.4, 71, 71.425, null])
    for (const wrong of ['71.4 kg', '-71', '7 1', '1e2', '71.', '.5', '71.4.1', '1234', 'NaN', '71.4256']) {
      expect(typedKilograms(wrong), wrong).toBeUndefined()
    }
  })
})

describe('what the chart draws', () => {
  it('is the range, a year unless the address says another', () => {
    expect([null, 'x', '3m', 'all'].map(rangeKey)).toEqual(['year', 'year', '3m', 'all'])
    expect(shown(DATA, '3m').weights).toEqual([72.4, 72, null, 71.25])
    expect(shown({ ...DATA, today: '2027-12-20' }, 'year').days).toEqual([])
  })

  it('has an axis up to today, also when the last weeks have no weight', () => {
    const late = { ...DATA, today: '2027-02-01' }
    expect(shown(late, '3m')).toMatchObject({ from: '2026-11-02', to: '2027-02-01' })
    expect(shown(late, 'year')).toMatchObject({ from: '2026-02-01', to: '2027-02-01' })
    expect(shown(late, 'all')).toMatchObject({ from: '2025-10-01', to: '2027-02-01' })
    // Only today's: a week, not a moment.
    const one = { ...DATA, days: ['2026-12-20'], kilograms: [71.4], smoothed: [71.4], line_starts: ['2026-12-20'] }
    expect(shown(one, 'all')).toMatchObject({ from: '2026-12-14', to: '2026-12-20', starts: 1 })
  })

  it('shows some kilograms around weights that are close together', () => {
    expect(kilogramAxis([71.4])).toEqual({ min: 69, max: 74 })
    expect(kilogramAxis([71, null, 72])).toEqual({ min: 69, max: 74 })
    expect(kilogramAxis([68, 72.5])).toBeNull()
    expect([kilogramAxis([]), kilogramAxis([null])]).toEqual([null, null])
  })

  it('has a day without a value in every gap, so no line crosses it', () => {
    const all = shown(DATA, 'all')
    expect(all.days).toEqual(['2025-10-01', '2026-10-31', '2026-11-01', '2026-11-02', '2026-12-18', '2026-12-19'])
    expect(all.smoothed).toEqual([75, null, 72.4, 72.2, null, 71.25])
    expect(all.starts).toBe(3)
    // Cut in the middle of a line: the first day shown begins one.
    expect(shown({ ...DATA, today: '2027-02-01' }, '3m')).toMatchObject({ days: ['2026-11-02', '2026-12-18', '2026-12-19'], starts: 2 })
  })
})
