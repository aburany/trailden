// The cards' words: every number made up, every expected text worked out by hand.
import { describe, expect, it } from 'vitest'
import type { HomeCardKey, HomeSportCard, HomeSuggestion } from '../api/home'
import { addDays } from '../format/units'
import { SPORTS } from '../sport'
import { allOf, answeredText, barsText, cardName, cardPending, suggestionText, weekBars, weightStats, yearStats } from './homeCardsText'

const KEYS: HomeCardKey[] = ['ride', 'run', 'swim', 'walk_hike', 'ski', 'row', 'multisport', 'strength', 'weight']
const MONDAY = '2026-02-09' // the first of the twelve; the last is 27 April

function card(distances: number[], changes: Partial<HomeSportCard> = {}): HomeSportCard {
  return {
    sport: 'swim', measure: 'distance',
    weeks: distances.map((distance, i) => ({
      start: addDays(MONDAY, 7 * i), workouts: distance > 0 ? 2 : 0, pending: 0, distance_m: distance, moving_s: distance,
    })),
    this_year: { year: 2026, through: '2026-04-30', workouts: 31, distance_m: 45_250, moving_s: 86_400 },
    last_year: { year: 2025, through: '2025-04-30', workouts: 1, distance_m: 0, moving_s: 1800 },
    latest: {} as HomeSportCard['latest'], ...changes,
  }
}

describe('the suggestion', () => {
  const said = (key: HomeCardKey, show: boolean, count = 5) => suggestionText({ key, show, count, of_weeks: 6 } satisfies HomeSuggestion)
  it('is one sentence and one question', () => {
    expect(said('swim', true)).toBe('You swam in 5 of the last 6 weeks. Show swimming on Home?')
    expect(said('ride', true, 6)).toBe('You rode in each of the last 6 weeks. Show riding on Home?')
    expect(said('strength', true, 3)).toBe('You did strength training in 3 of the last 6 weeks. Show strength training on Home?')
    expect(said('weight', true, 12)).toBe('You have a weight for 12 days of the last 6 weeks. Show your weight on Home?')
    expect(said('walk_hike', false, 0)).toBe('No walk or hike for 6 weeks. Hide its card?')
    expect(said('weight', false, 0)).toBe('No weight for 6 weeks. Hide its card?')
  })
  it('has words for every card', () => {
    for (const key of KEYS) {
      expect(`${said(key, true)}${said(key, false)}${cardName(key)}${answeredText(key, 'hide')}`).not.toMatch(/undefined/)
    }
    expect(cardName('walk_hike')).toBe(SPORTS.walk_hike.label)
    expect(allOf('swim')).toBe('All swims')
  })
})

describe('a sport\'s card', () => {
  it('has a bar for each week, the highest filling the height', () => {
    const bars = weekBars(card([0, 3000, 1500, 10, 0, 0, 0, 0, 0, 0, 0, 2000]))
    expect(bars.map((bar) => bar.height)).toEqual([0, 100, 50, 4, 0, 0, 0, 0, 0, 0, 0, 67]) // 10 m still shows
    expect(barsText(card([0, 3000, 1500]))).toBe('3 weeks, at most 3.0 km a week')
    expect(barsText(card([0, 0]))).toBe('2 weeks')
    expect(bars[0].words).toBe('Week of Mon 9 Feb 2026: none')
    expect(bars[1].words).toBe('Week of Mon 16 Feb 2026: 3.0 km, 2 workouts')
    expect(bars[11].words).toBe('This week: 2.0 km, 2 workouts')
  })
  it('counts time where there is no distance', () => {
    const gym = card([0, 3600, 1800], { sport: 'strength', measure: 'moving_time' })
    expect(weekBars(gym)[1].words).toBe('Week of Mon 16 Feb 2026: 1:00:00, 2 workouts')
    expect(yearStats(gym).map((stat) => stat.value)).toEqual(['24:00:00', '30:00'])
  })
  it('shows a week whose workouts wait, and says so', () => {
    const waits = card([0, 0])
    waits.weeks[1] = { ...waits.weeks[1], workouts: 1, pending: 1 }
    expect(weekBars(waits)[1]).toMatchObject({ height: 4, words: 'This week: 1 workout, 1 still being worked out' })
    expect(cardPending(waits)).toBe('1 workout is still being worked out and not in the numbers yet.')
    expect(cardPending(card([1, 2]))).toBeNull()
  })
  it('puts this year next to last year up to the same day', () => {
    expect(yearStats(card([]))).toEqual([
      { key: 'this-year', name: '2026', value: '45.3 km', note: '31 workouts' },
      { key: 'last-year', name: '2025, to 30 Apr', value: '0.0 km', note: '1 workout' }])
    const none = card([])
    none.last_year = { ...none.last_year, workouts: 0 }
    expect(yearStats(none)[1]).toMatchObject({ value: '–', note: 'no workouts' })
  })
})

it('says how the weight changed, with no word for better or worse', () => {
  const found = (four: number | null, twelve: number | null) => weightStats({
    day: '2026-04-29', kilograms: 70.26,
    four_weeks: four === null ? null : { since: '2026-04-01', kilograms: four },
    twelve_weeks: twelve === null ? null : { since: '2026-02-04', kilograms: twelve },
  }).map((stat) => `${stat.name}: ${stat.value} (${stat.note})`)
  expect(found(-0.44, 1.25)).toEqual(['Last: 70.3 kg (29 Apr 2026)', '4 weeks: −0.4 kg (since 1 Apr)', '12 weeks: +1.3 kg (since 4 Feb)'])
  expect(found(0.04, null).slice(1)).toEqual(['4 weeks: 0.0 kg (since 1 Apr)', '12 weeks: – (no weight then)'])
  // A year back: said, for the last weight's is another.
  expect(weightStats({ day: '2026-01-20', kilograms: 70, four_weeks: { since: '2025-12-23', kilograms: 0.2 }, twelve_weeks: null })[1].note)
    .toBe('since 23 Dec 2025')
})
