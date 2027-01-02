import { describe, expect, it } from 'vitest'
import { exploredCall, exploredPollInterval, type Explored } from './api/explored'
import { newSquaresText, notVisitedText, passedText, soFar, sportText, squaresText, visitText } from './explored'

const line = (total: number, fresh: number | null, block: number, sport: Explored['sport'] = null, year: number | null = 2026, pending = false) =>
  squaresText({ total, new: fresh, block, sport, year, pending })

describe('the line over the map', () => {
  it('says how many squares, how many were new, and the largest block', () => {
    expect(line(412, 38, 7)).toBe('412 squares, 38 of them new in 2026. Largest block: 7 x 7.')
    expect(line(1412, 1038, 7)).toBe('1,412 squares, 1,038 of them new in 2026. Largest block: 7 x 7.')
    expect(line(412, null, 7, null, null)).toBe('412 squares. Largest block: 7 x 7.')
  })
  it('reads well with none, one or all', () => {
    expect(line(12, 0, 2)).toBe('12 squares, none of them new in 2026. Largest block: 2 x 2.')
    expect(line(12, 12, 2)).toBe('12 squares, all of them new in 2026. Largest block: 2 x 2.')
    expect(line(1, 1, 1)).toBe('1 square, new in 2026. Largest block: 1 x 1.')
    expect(line(1, 0, 1)).toBe('1 square, not a new one in 2026. Largest block: 1 x 1.')
    expect(line(0, 0, 0)).toBe('No squares in 2026.')
    expect(line(0, null, 0, null, null)).toBe('No squares yet.')
  })
  it('calls nothing new while older workouts are being worked out', () => {
    expect(line(412, 400, 7, null, 2026, true)).toBe('412 squares so far.')
    expect(line(0, 0, 0, null, 2026, true)).toBe('No squares so far.')
    expect(line(0, 0, 0, 'run', null, true)).toBe('Only Run: no squares so far.')
  })
  it('names the sport first when one is chosen', () => {
    expect(line(40, 4, 3, 'ride')).toBe('Only Ride: 40 squares, 4 of them new in 2026. Largest block: 3 x 3.')
    expect(line(0, 0, 0, 'run')).toBe('Only Run: no squares in 2026.')
  })
})

describe('a tapped square', () => {
  const passed = (workouts: number, inYear: number, year: number | null = 2026, soFar = false) =>
    passedText({ workouts, inYear, year, soFar })
  const notVisited = (year: number | null, { capped = false, pending = false, missing = false } = {}) =>
    notVisitedText({ year, capped, pending, missing })
  it('says how many passed, and how many of them in the year shown', () => {
    expect(passed(12, 4)).toBe('12 workouts passed here, 4 of them in 2026.')
    expect(passed(12, 12)).toBe('12 workouts passed here, all of them in 2026.')
    expect(passed(1, 1)).toBe('1 workout passed here.')
    expect(passed(1200, 1200, null)).toBe('1,200 workouts passed here.')
  })
  it('says first of all which sport it is about: its first visit is that sport\'s', () => {
    expect([sportText('run'), sportText(null)]).toEqual(['Only Run', null])
  })
  it('claims nothing for good while some workouts aren\'t in it', () => {
    expect([soFar({ pending: false, missing: false }), soFar({ pending: true, missing: false }), soFar({ pending: false, missing: true })]).toEqual([false, true, true])
    expect([visitText('First', false), visitText('Newest', false)]).toEqual(['First visit:', 'Newest visit:'])
    expect([visitText('First', true), visitText('Newest', true)]).toEqual(['First visit so far:', 'Newest visit so far:'])
    expect(passed(12, 4, 2026, true)).toBe('12 workouts passed here so far, 4 of them in 2026.')
    expect(passed(1, 1, null, true)).toBe('1 workout passed here so far.')
    expect(notVisited(null, { pending: true })).toBe('No workout found in this square so far.')
    expect(notVisited(2026, { missing: true })).toBe('No workout of 2026 found in this square so far.')
  })
  it('says so when he was not there, and never claims it when the map left some out', () => {
    expect(notVisited(2026)).toBe('No workout was in this square in 2026.')
    expect(notVisited(null)).toBe('No workout was in this square yet.')
    expect(notVisited(null, { capped: true, pending: true })).toBe('Nothing to show here: this map holds only the squares visited last.')
  })
})

describe('a workout\'s line', () => {
  it('is there when it was the first in a square', () => {
    expect([newSquaresText(5), newSquaresText(1), newSquaresText(0), newSquaresText(null)]).toEqual(['5 new squares', '1 new square', null, null])
  })
})

describe('the question', () => {
  it('names a year and a sport, never a place', () => {
    expect(exploredCall(2026, null)).toBe('/api/v1/explored?year=2026')
    expect(exploredCall('all', 'run')).toBe('/api/v1/explored?sport=run')
    expect(exploredCall('all', null)).toBe('/api/v1/explored')
  })
  it('is asked again only while something is being worked out', () => {
    const found = (pending: boolean, year: number | null) => ({ pending, year }) as Explored
    expect(exploredPollInterval(found(true, 2026))).toBe(30_000)
    expect(exploredPollInterval(found(true, null))).toBe(300_000)
    expect(exploredPollInterval(found(false, 2026))).toBe(false)
    expect(exploredPollInterval(undefined)).toBe(false)
  })
})
