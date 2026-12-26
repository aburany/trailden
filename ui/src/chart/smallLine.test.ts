import { describe, expect, it } from 'vitest'
import { indexAt, pathOf, scaleOf, xOf, yOf } from './smallLine'

describe('Home\'s small chart', () => {
  it('has round lines around its values', () => {
    expect(scaleOf([42, 61.5, null, 78])).toEqual({ min: 40, max: 80, lines: [40, 60, 80] })
    expect(scaleOf([50, 50])).toEqual({ min: 50, max: 55, lines: [50, 55] }) // flat: still a height to draw on
    expect(scaleOf([null])).toEqual({ min: 0, max: 1, lines: [] })
  })

  it('draws from the first day at the left to the last at the right, with a gap for a day without a value', () => {
    const scale = { min: 0, max: 100, lines: [] }
    expect(pathOf([0, 50, null, 100, 25], scale)).toBe('M0.00 100.00L25.00 50.00M75.00 0.00L100.00 75.00')
    expect(pathOf([0, 50, 100], scale, 1)).toBe('M50.00 50.00L100.00 0.00')
    expect([xOf(0, 1), yOf(100, scale)]).toEqual([100, 0])
  })

  it('finds the day under the pointer, and never one outside', () => {
    expect([indexAt(0, 42), indexAt(0.5, 43), indexAt(1, 42), indexAt(1.2, 42), indexAt(-0.1, 42)]).toEqual([0, 21, 41, 41, 0])
  })
})
