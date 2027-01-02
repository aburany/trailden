import { describe, expect, it } from 'vitest'
import type { SleepLast, SleepNight, SleepNow, SleepRemark, SleepUsuals } from '../api/sleep'
import { sleepCardText, sleepStats, suggestionText } from './homeCardsText'
import {
  barText, besideText, comparedText, hours, mainFacts, minutesOf, monthOf, monthText, monthsByYear, moreFacts, nightLine, noUsualText, rangeKey, remarkText, shown,
  situationText, stages, usuallyText,
} from './sleepText'

const NO_USUAL: SleepUsuals = {
  start: null, end: null, asleep_s: null, light_s: null, deep_s: null, rem_s: null, awake_s: null, wake_ups: null, got_up: null, to_sleep_s: null,
  heart_rate: null, lowest_heart_rate: null, breathing: null, snoring_s: null, hrv_start: null, hrv_end: null,
}
const NIGHT: SleepNight = {
  start: '2026-12-19T23:15:00+01:00', end: '2026-12-20T06:50:00+01:00', parts: 1, asleep_s: 25_920, in_bed_s: 27_300, light_s: 14_400,
  deep_s: 5_400, rem_s: 6_120, awake_s: 1_380, wake_ups: 2, got_up: 1, to_sleep_s: 600, heart_rate: 51.4, lowest_heart_rate: 44, breathing: 14.2,
  snoring_s: null, hrv_start: null, hrv_end: null,
}
const of = (low: number, middle: number, high: number) => ({ low, middle, high, nights: 28 })
const LAST: SleepLast = {
  day: { day: '2026-12-20', night: NIGHT, naps: [] },
  usual: { ...NO_USUAL, asleep_s: of(23_400, 24_600, 25_200), start: of(-100, -80, -60), end: of(400, 410, 430), wake_ups: of(1, 2, 3), heart_rate: of(46.5, 48, 49.6) },
}
const NOW: SleepNow = { situation: 'here', running: false, look: false, failing: false }

describe('the words of the page "Sleep"', () => {
  it('says lengths in hours and whole minutes', () => {
    expect([25_920, 25_170, 3_600, 2_700, 20, 3_599, null].map(hours)).toEqual(['7 h 12 min', '7 h', '1 h', '45 min', '0 min', '1 h', '–'])
  })

  it('counts a clock from the midnight his day begins with, so it never jumps', () => {
    expect([minutesOf('2026-12-19T23:15:00+01:00', '2026-12-20'), minutesOf('2026-12-20T00:10:00+01:00', '2026-12-20')]).toEqual([-45, 10])
    expect(usuallyText('clock', of(-45, 0, 10))).toBe('usually 23:15 to 00:10')
  })

  it('compares as more or less, later or earlier, and as usual inside the usual range', () => {
    expect(comparedText('length', 25_920, of(23_400, 24_600, 25_200))).toBe('22 min more than usual')
    expect(comparedText('length', 18_000, of(23_400, 24_600, 25_200))).toBe('1 h 50 min less than usual')
    expect(comparedText('clock', 95, of(-20, 5, 10))).toBe('1 h 30 min later than usual')
    expect(comparedText('clock', -45, of(-20, 5, 10))).toBe('50 min earlier than usual')
    expect(comparedText('count', 6, of(1, 2, 3))).toBe('4 more than usual')
    expect(comparedText('count', 51.4, of(46, 48, 51.2))).toBe('as usual') // both show 51
    expect(comparedText('length', 23_400, of(23_400, 24_600, 25_200))).toBe('as usual')
    expect([comparedText('count', null, of(1, 2, 3)), comparedText('count', 2, null), usuallyText('count', null)]).toEqual([null, null, null])
    expect(usuallyText('count', of(2, 2, 2))).toBe('usually 2')
    expect(usuallyText('length', of(3780, 4500, 5160))).toBe('usually 1\u00a0h\u00a03\u00a0min to 1\u00a0h\u00a026\u00a0min')
  })

  it('shows what was measured and leaves out the rest', () => {
    expect(mainFacts(LAST, NIGHT).map(({ name, value, compared }) => [name, value, compared])).toEqual([
      ['Began', '23:15', '35 min later than usual'], ['Ended', '06:50', 'as usual'], ['Woke up in bed', '2 times', 'as usual'],
      ['Got up', '1 time', null], ['Heart rate', '51 bpm', '3 more than usual'], ['Breathing', '14 a minute', null]])
    expect(moreFacts(LAST, NIGHT).map(({ key }) => key)).toEqual(['to_sleep_s', 'lowest_heart_rate'])
    expect(mainFacts(LAST, { ...NIGHT, heart_rate: null, breathing: null, wake_ups: 1 }).map(({ value }) => value)).toEqual(['23:15', '06:50', '1 time', '1 time'])
  })

  it('shares the bar out between the stages', () => {
    const found = stages(LAST, NIGHT)
    expect(found.map(({ stage, value }) => [stage, value])).toEqual([['deep', '1 h 30 min'], ['light', '4 h'], ['rem', '1 h 42 min'], ['awake', '23 min']])
    expect(found.reduce((sum, { share }) => sum + share, 0)).toBeCloseTo(100)
    expect(stages(LAST, { ...NIGHT, rem_s: null }).map(({ stage }) => stage)).toEqual(['deep', 'light', 'awake'])
    expect(stages(LAST, { ...NIGHT, deep_s: null, light_s: null, rem_s: null, awake_s: 0 })).toEqual([])
  })

  it('has a sentence for every situation but the one where last night is here', () => {
    const all = ['waiting', 'none', 'never', 'first', 'refused', 'not_connected'] as const
    const said = all.flatMap((situation) => [true, false].map((running) => situationText({ ...NOW, situation, running }, true)))
    expect(said.every((text) => text !== null && text.length > 10)).toBe(true)
    expect(situationText(NOW, true)).toBeNull()
    expect(situationText({ ...NOW, situation: 'none' }, false)).toBe('There is no night yet, only sleep in the day.')
    expect(situationText({ ...NOW, situation: 'none', running: true }, true)).toContain('asking Withings')
    expect([noUsualText(NO_USUAL) === null, noUsualText(LAST.usual)]).toEqual([false, null])
  })

  it('names what was unusual, and the hard days before it', () => {
    const said = (far: SleepRemark['far'], hard_days = 0, nights = 28) => remarkText({ nights, nights_needed: 20, far, hard_days }).replaceAll('\u00a0', ' ')
    expect(said([{ sign: 'asleep_s', by: -4800 }, { sign: 'heart_rate', by: 6 }], 2)).toBe('Unusual for you: slept 1 h 20 min less, heart rate 6 higher. Two hard days before it.')
    expect(said([{ sign: 'asleep_s', by: 5400 }], 1)).toBe('Unusual for you: slept 1 h 30 min more. A hard day before it.')
    expect(said([{ sign: 'heart_rate', by: -4 }, { sign: 'breathing', by: -1 }])).toBe('Unusual for you: heart rate 4 lower, breathing 1 a minute slower.')
    expect(said([{ sign: 'breathing', by: 2 }])).toBe('Unusual for you: breathing 2 a minute faster.')
    expect(said([])).toBe('Nothing unusual for you.')
    expect(said(null, 0, 12)).toBe('There are 12 nights to compare this one with. From 20 on, this line says what was unusual for you.')
    expect([0, 1].map((nights) => said(null, 0, nights).split('.')[0])).toEqual(['There are no nights to compare this one with', 'There is 1 night to compare this one with'])
  })

  it('names the difference that stands beside the number', () => {
    // The server's rule gives `by` as both are shown; the page compares the same two numbers.
    const usual = of(24_000, 25_210, 26_000)
    expect(comparedText('length', 20_390, usual)).toBe('1 h 20 min less than usual')
    expect(remarkText({ nights: 28, nights_needed: 20, hard_days: 0, far: [{ sign: 'asleep_s', by: -4800 }] })).toContain('1\u00a0h\u00a020\u00a0min less')
  })

  it('never calls a number good or bad', () => {
    const remarks = [-1, 1].map((way) => remarkText({ nights: 28, nights_needed: 20, hard_days: 2, far: (['asleep_s', 'heart_rate', 'breathing'] as const).map((sign) => ({ sign, by: way * 1800 })) }))
    const all = JSON.stringify([remarks, mainFacts(LAST, NIGHT), stages(LAST, NIGHT), sleepStats(LAST), situationText({ ...NOW, situation: 'waiting' }, true)])
    expect(all).not.toMatch(/\b(good|bad|better|worse|poor|healthy|score|too (little|much))\b/i)
  })
})

describe('the list', () => {
  it('goes from month to month that has a night', () => {
    const months = [{ month: '2026-12', days: 9 }, { month: '2026-10', days: 3 }, { month: '2026-09', days: 30 }]
    expect(monthOf(months, null)).toEqual({ month: '2026-12', earlier: '2026-10', later: null })
    expect(monthOf(months, '2026-10')).toEqual({ month: '2026-10', earlier: '2026-09', later: '2026-12' })
    expect(monthOf(months, '2026-11').month).toBe('2026-12')
    expect(monthOf([], '2026-11')).toEqual({ month: null, earlier: null, later: null })
    expect(monthsByYear([{ month: '2027-01', days: 1 }, ...months, { month: '2024-12', days: 2 }])).toEqual([
      { year: '2027', months: ['2027-01'] }, { year: '2026', months: ['2026-12', '2026-10', '2026-09'] }, { year: '2024', months: ['2024-12'] }])
  })

  it('says a night, a nap and the month in a line', () => {
    expect([nightLine(NIGHT), nightLine({ ...NIGHT, wake_ups: null, got_up: null }), nightLine({ ...NIGHT, wake_ups: 1, got_up: 2, heart_rate: null })])
      .toEqual(['2 wake-ups, got up once, 51 bpm', '51 bpm', '1 wake-up, got up twice'])
    expect([0, 1, 3].map((got_up) => nightLine({ ...NIGHT, wake_ups: 0, got_up, heart_rate: null }))).toEqual(['no wake-ups', 'no wake-ups, got up once', 'no wake-ups, got up 3 times'])
    const nap = { start: '2026-12-20T14:05:00+01:00', end: '2026-12-20T14:50:00+01:00', asleep_s: 2_400, nap: true }
    expect([besideText(nap), besideText({ ...nap, nap: false })]).toEqual(['Nap 14:05 to 14:50, 40 min asleep', 'Also slept 14:05 to 14:50, 40 min asleep'])
    expect(monthText({ days: [{ ...LAST.day, machine: null }, { day: '2026-12-19', night: null, naps: [], machine: null }] })).toBe('1 night, 7 h 12 min asleep on average')
    expect(monthText({ days: [] })).toBeNull()
  })
})

describe('what the chart draws', () => {
  // A year that ends on Sunday 20 Dec 2026: the last day's number is 364.
  const PAGE = { today: '2026-12-20', first: '2025-12-21', asleep_s: Array.from({ length: 365 }, (_, i) => i % 7 === 0 ? null : 25_200), load: Array.from({ length: 365 }, (_, i) => i < 300 ? null : 10) }

  it('is the last days, 30 unless the address says another', () => {
    expect([null, 'x', '90', 'year'].map(rangeKey)).toEqual(['30', '30', '90', 'year'])
    const month = shown(PAGE, '30')
    expect([month.days.length, month.days[0], month.days.at(-1), month.weekly]).toEqual([30, '2026-11-21', '2026-12-20', false])
    expect([month.asleep.length, month.load.length]).toEqual([30, 30])
    expect(barText(month, 29)).toBe('Sun 20 Dec 2026\nNo night\nTraining load: 10')
  })

  it('is a week a bar over a year: the nights\' average, the loads added up', () => {
    const year = shown(PAGE, 'year')
    expect([year.days.length, year.days[0], year.days.at(-1)]).toEqual([52, '2025-12-22', '2026-12-14'])
    expect([year.nights.at(-1), year.asleep.at(-1), year.load.at(-1), year.load[0]]).toEqual([6, 25_200, 70, null])
    expect(barText(year, 51)).toBe('Week of Mon 14 Dec 2026\nAsleep: 7 h a night (6 nights)\nTraining load: 70')
    // On a Monday the last week is one day long.
    expect(shown({ ...PAGE, today: '2026-12-21', first: '2025-12-22' }, 'year')).toMatchObject({ days: expect.arrayContaining(['2026-12-21', '2025-12-29']) })
  })
})

describe('the sleep on Home', () => {
  it('says how long and when, next to the usual', () => {
    expect(sleepStats(LAST)).toEqual([
      { key: 'asleep', name: 'Asleep', value: '7 h 12 min', note: '22 min more than usual' },
      { key: 'times', name: 'From and to', value: '23:15–06:50', note: 'began 35 min later, ended as usual' }])
    expect(sleepStats({ ...LAST, usual: NO_USUAL }).map(({ note }) => note)).toEqual([undefined, undefined])
    expect(sleepStats({ ...LAST, usual: { ...LAST.usual, start: of(-50, -45, -40) } })[1].note).toBe('as usual')
  })

  it('says which night it is, and what is so with last night', () => {
    expect(sleepCardText(LAST, NOW, '2026-12-20')).toBe('Last night.')
    expect(sleepCardText(LAST, { ...NOW, situation: 'waiting' }, '2026-12-21')).toBe('The night to Sun 20 Dec 2026. Last night isn’t here yet.')
    expect(sleepCardText(LAST, { ...NOW, situation: 'waiting', running: true }, '2026-12-21')).toContain('Asking Withings')
    expect(sleepCardText(LAST, { ...NOW, situation: 'none' }, '2026-12-22')).toBe('The night to Sun 20 Dec 2026. No night for today has come from Withings.')
  })

  it('has words for its suggestion', () => {
    expect(suggestionText({ key: 'sleep', show: true, count: 4, of_weeks: 8 })).toBe('You slept on the mat in 4 nights of the last 8 weeks. Show your sleep on Home?')
    expect(suggestionText({ key: 'sleep', show: false, count: 0, of_weeks: 8 })).toBe('No night for 8 weeks. Hide its card?')
  })
})
