import { describe, expect, it } from 'vitest'
import type { ProgressComparison } from '../api/progress'
import { alone, axis, changeText, chartText, paceAt, paceThenText, rangeText, signed, stateText } from './progressText'

const compared: ProgressComparison = {
  against: 'a_year', words: 'Faster than a year ago.', has_word: true, why_not: null, change: 10.2, low: 6, high: 14.5, reasons: [],
}

/** As it is written: a number and its "%" never on two lines. */
const joined = (text: string) => text.replaceAll(' %', '\u00a0%')

describe('the numbers', () => {
  it('says a change in words, so no sign contradicts the chart', () => {
    const says = (change: Partial<ProgressComparison>, pace = true) => changeText({ ...compared, ...change }, pace)
    expect(says({})).toBe(joined('10 % faster than then (likely 6 % to 15 %)'))
    expect(says({ change: -6, low: -9, high: -3 })).toBe(joined('6 % slower than then (likely 3 % to 9 %)'))
    expect(says({ change: -6, low: -9, high: -3 }, false)).toBe(joined('6 % worse than then (likely 3 % to 9 %)'))
    expect(says({ change: 1, low: -2, high: 4 }, false)).toBe(joined('1 % better than then (likely 2 % worse to 4 % better)'))
    expect(says({ change: 0.2, low: -2, high: 2 })).toBe(joined('The same as then (likely 2 % slower to 2 % faster)'))
  })

  it('gives only the range where it can\'t be told', () => {
    const says = (low: number, high: number) => changeText({ ...compared, has_word: false, change: (low + high) / 2, low, high }, false)
    expect(says(-3, 6)).toBe(joined('Likely between 3 % worse and 6 % better than then'))
    expect(says(2, 9)).toBe(joined('Likely between 2 % and 9 % better than then'))
    expect(says(-9, -2)).toBe(joined('Likely between 2 % and 9 % worse than then'))
    expect(changeText({ ...compared, change: null, low: null, high: null }, true)).toBeNull()
  })

  it('writes a change in whole per cents with its sign', () => {
    expect([10.2, -3.4, 0.4, -0.4, 0].map(signed)).toEqual(['+10 %', '−3 %', '0 %', '0 %', '0 %'].map(joined))
    expect(rangeText({ low: -0.9, high: 5.3 })).toBe(joined('−1 % to +5 %'))
    expect(rangeText({ low: null, high: null })).toBeNull()
  })

  it('says a pace for a level: slower is a longer time', () => {
    expect(paceAt(110, 0)).toBe('1:50')
    expect(paceAt(110, -10)).toBe('2:02')
    expect(paceAt(110, 10)).toBe('1:40')
  })

  it('says the pace of then: 10 % faster now was a longer time then', () => {
    expect(paceThenText(110, { ...compared, change: 10 })).toBe('1:50 per 100 m now, about 2:01 then')
    expect(paceThenText(null, compared)).toBeNull()
    expect(paceThenText(110, { ...compared, change: null })).toBeNull()
    expect(paceThenText(110, { ...compared, has_word: false })).toBeNull()
  })
})

describe('the axis', () => {
  it('holds the whole line, its range and 0 in round steps', () => {
    expect(axis({ changes: [-12, -8, 0], lows: [-16, -11, -3], highs: [-7, -5, 3] })).toEqual({ min: -20, max: 5, interval: 5, cut: false })
    expect(axis({ changes: [3, 0], lows: [1, 0], highs: [4, 0] })).toEqual({ min: 0, max: 4, interval: 1, cut: false })
  })

  it('cuts a range that would press the line flat, never the line', () => {
    const found = axis({ changes: [-2, 0], lows: [-60, -1], highs: [80, 1] })
    expect(found.cut).toBe(true)
    expect(found.min).toBeLessThanOrEqual(-2)
    expect(found.max - found.min).toBeLessThan(30)
  })

  it('has a height with a flat line, and with gaps', () => {
    expect(axis({ changes: [0], lows: [0], highs: [0] })).toMatchObject({ min: 0, max: 1 })
    expect(axis({ changes: [null, 0], lows: [null, -2], highs: [null, 2] })).toMatchObject({ min: -2, max: 2 })
  })

  it('finds the points between two gaps', () => {
    expect([...alone([1, null, 2, null, 3, 4])]).toEqual([0, 2])
    expect([...alone([1, 2])]).toEqual([])
  })
})

describe('the words', () => {
  it('says why there is no answer, or an older one', () => {
    const fine = { files: 'read', files_left: 0, state: 'current', failing: false } as const
    expect(stateText(fine)).toBeNull()
    expect(stateText({ ...fine, files: 'reading', files_left: 120, state: 'waiting' })).toContain('120 files to go')
    expect(stateText({ ...fine, files: 'unread', files_left: 1, state: 'waiting' })).toBe('1 file is still to be read for this page. The app goes on within the hour.')
    expect(stateText({ ...fine, state: 'waiting' })).toContain('being worked out')
    expect(stateText({ ...fine, state: 'updating' })).toContain('Something changed')
    expect(stateText({ ...fine, state: 'new_week' })).toBe('New week: the answers are being worked out. They come within the hour.')
  })

  it('says when it has not worked for more than a day', () => {
    const failing = { files: 'read', files_left: 0, state: 'updating', failing: true } as const
    expect(stateText(failing)).toContain('These are the older ones')
    expect(stateText({ ...failing, state: 'new_week' })).toContain('These are the older ones')
    expect(stateText({ ...failing, state: 'waiting' })).toMatch(/^The answers could not be worked out/)
    expect(stateText({ ...failing, files: 'unread', files_left: 3, state: 'waiting' })).toMatch(/^3 files could not be read/)
    expect(stateText({ ...failing, files: 'reading', files_left: 3, state: 'waiting' })).toContain('3 files to go')
  })

  it('says what 0 and up are', () => {
    expect(chartText({ measured: 'Your power at the same heart rate.', pace: false, told_for: '2026-12-28' }))
      .toBe(joined('Your power at the same heart rate. 0 % is you on Mon 28 Dec 2026. Up is better.'))
  })
})
