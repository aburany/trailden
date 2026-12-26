// The heatmap's colours (heatmap round 3): how many workouts pass a place, on a log scale whose dark end depends on
// how many workouts are drawn, and the legend that says it.
import { describe, expect, it } from 'vitest'
import { COLOURS, colourOf, legendOf, shareOf, topOf } from './heatScale'

const grey = (rgb: readonly number[]) => 0.3 * rgb[0] + 0.59 * rgb[1] + 0.11 * rgb[2]

describe('the scale\'s dark end', () => {
  it('is about a fifth of the workouts drawn, as a round number', () => {
    expect(topOf(90)).toBe(20)
    expect(topOf(209)).toBe(50)
    expect(topOf(900)).toBe(200)
  })
  it('is never under 5 nor over 200', () => {
    expect([0, 1, 3, 20].map(topOf)).toEqual([5, 5, 5, 5])
    expect([2000, 100_000].map(topOf)).toEqual([200, 200])
  })
  it('never falls when more workouts are drawn', () => {
    let last = 0
    for (let n = 0; n < 3000; n += 1) {
      expect(topOf(n)).toBeGreaterThanOrEqual(last)
      last = topOf(n)
    }
  })
})

describe('a count\'s colour', () => {
  it('runs from 0 for one workout to 1 at the dark end and past it, in even steps for each doubling', () => {
    expect(shareOf(1, 20)).toBe(0)
    expect(shareOf(20, 20)).toBe(1)
    expect(shareOf(300, 20)).toBe(1)
    expect(shareOf(0, 20)).toBe(0)
    expect(shareOf(8, 64) - shareOf(4, 64)).toBeCloseTo(shareOf(32, 64) - shareOf(16, 64), 10)
  })
  it('is the first colour once, the last at the dark end, and darker with every workout between', () => {
    expect(colourOf(1, 50)).toEqual(COLOURS[0].rgba)
    expect(colourOf(50, 50)).toEqual(COLOURS[COLOURS.length - 1].rgba)
    for (let count = 1; count < 50; count += 1) expect(grey(colourOf(count + 1, 50))).toBeLessThan(grey(colourOf(count, 50)))
  })
  it('tells ten passes from three hundred when every year is drawn', () => {
    expect(grey(colourOf(10, topOf(900))) - grey(colourOf(300, topOf(900)))).toBeGreaterThan(50)
  })
})

describe('the legend', () => {
  it('names one workout, the dark end with a plus, and a few between, each where the scale has it', () => {
    expect(legendOf(20).map((tick) => tick.label)).toEqual(['1', '5', '20+'])
    expect(legendOf(200).map((tick) => tick.label)).toEqual(['1', '5', '20', '200+'])
    expect(legendOf(5).map((tick) => tick.label)).toEqual(['1', '2', '5+'])
    for (const top of [5, 10, 20, 50, 100, 200]) {
      const ticks = legendOf(top)
      for (const tick of ticks) expect(tick.at).toBe(shareOf(tick.count, top))
      for (let i = 1; i < ticks.length; i += 1) expect(ticks[i].at - ticks[i - 1].at).toBeGreaterThan(0.2) // room for the words
    }
  })
})
