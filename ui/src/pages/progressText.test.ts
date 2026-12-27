import { describe, expect, it } from 'vitest'
import type { ProgressComparison } from '../api/progress'
import { alone, axis, chartText, paceAt, paceThenText, rangeText, signed, stateText } from './progressText'

const compared: ProgressComparison = {
  against: 'a_year', words: 'Faster than a year ago.', has_word: true, why_not: null, change: 10.2, low: 6, high: 14.5, reasons: [],
}

describe('the numbers', () => {
  it('writes a change in whole per cents with its sign', () => {
    expect([10.2, -3.4, 0.4, -0.4, 0].map(signed)).toEqual(['+10 %', '−3 %', '0 %', '0 %', '0 %'])
    expect(rangeText({ low: -0.9, high: 5.3 })).toBe('−1 % to +5 %')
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
    expect(stateText({ files: 'read', files_left: 0, state: 'current' })).toBeNull()
    expect(stateText({ files: 'reading', files_left: 120, state: 'waiting' })).toContain('120 files to go')
    expect(stateText({ files: 'unread', files_left: 1, state: 'waiting' })).toBe('1 file is still to be read for this page. The next update does it.')
    expect(stateText({ files: 'read', files_left: 0, state: 'waiting' })).toContain('being worked out')
    expect(stateText({ files: 'read', files_left: 0, state: 'updating' })).toContain('Something changed')
  })

  it('says what 0 and up are', () => {
    expect(chartText({ measured: 'Your power at the same heart rate.', pace: false, told_for: '2026-12-28' }))
      .toBe('Your power at the same heart rate. 0 % is Mon 28 Dec 2026. Up is better.')
  })
})
