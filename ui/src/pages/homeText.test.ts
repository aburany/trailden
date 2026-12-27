// Home's words: every number made up, every expected text worked out by hand.
import { describe, expect, it } from 'vitest'
import type { HomeRecord, HomeWeek } from '../api/home'
import { betterText, homeNotes, lateNote, recordText, streakText, usualText, weekNotTraining, weekPending, weekStats } from './homeText'

const week: HomeWeek = {
  start: '2026-04-27', through: '2026-04-30', workouts: 2, pending: 0, distance_m: 35_000, moving_s: 5100, load_points: 77.4,
  not_training: 0,
  sports: [
    { sport: 'ride', workouts: 1, distance_m: 30_000, usual_distance_m: 0 },
    { sport: 'run', workouts: 1, distance_m: 5000, usual_distance_m: 4500 },
  ],
  weeks: 8, weeks_needed: 3, usual: { workouts: 1.5, moving_s: 2700, load_points: 45, pending: 0 },
}

const record: HomeRecord = {
  sport: 'run', effort: 'distance:5k', value: 1498.4, unit: 's', race_clock_s: null, day: '2026-04-28',
  before_value: 1510.2, before_race_clock_s: null, before_day: '2026-03-02', compared_value: 1498.4, compared_before: 1510.2,
}
const better = (changes: Partial<HomeRecord>) => betterText({ ...record, ...changes })

describe('this week', () => {
  it('stands next to the usual one, number by number', () => {
    expect(weekStats(week).map(({ name, value, note }) => [name, value, note])).toEqual([
      ['Moving time', '1:25:00', 'usually 45:00'], ['Ride', '30.0 km', 'usually none'], ['Run', '5.0 km', 'usually 4.5 km'],
      ['Load', '77', 'usually 45'], ['Workouts', '2', 'usually 1.5']])
    expect(usualText(week)).toBe('“Usually” is the middle value of your last 8 weeks, each counted up to Thursday. Weeks off count as 0.')
    expect(usualText({ ...week, through: '2026-05-03' })).toContain('your last 8 whole weeks.')
  })

  it('claims nothing usual while there are too few weeks', () => {
    const early: HomeWeek = { ...week, weeks: 2, usual: null, sports: [{ ...week.sports[1], usual_distance_m: null }] }
    expect(weekStats(early).every((stat) => stat.note === undefined)).toBe(true)
    expect(usualText(early)).toBe('Your usual week shows here once there are 3 full weeks of workouts to work it out from (2 so far).')
    expect(usualText({ ...early, weeks: 0 })).toMatch(/work it out from\.$/)
  })

  it('says what is not counted yet', () => {
    expect(weekPending(week)).toBeNull()
    expect(weekPending({ ...week, pending: 1 })).toBe('1 workout of this week is still being worked out and not in the numbers yet.')
    expect(weekPending({ ...week, pending: 2 })).toBe('This week’s workouts are still being worked out: the numbers come then.')
    expect(weekPending({ ...week, usual: { workouts: 1, moving_s: 1, load_points: 1, pending: 3 } }))
      .toBe('The usual numbers may still rise: 3 workouts of those weeks are still being worked out.')
  })
})

describe('workouts marked "Not training"', () => {
  it('are said beside the numbers that leave them out', () => {
    expect(weekNotTraining(week)).toBeNull()
    expect(weekNotTraining({ not_training: 1 })).toBe('1 workout marked “Not training” is not in these numbers.')
    expect(weekNotTraining({ not_training: 2 })).toBe('2 workouts marked “Not training” are not in these numbers.')
  })
})

describe('a new record next to the one before', () => {
  it('says the difference of the two numbers as they are shown', () => {
    expect(better({})).toBe('0:12 faster than before') // 25:10 to 24:58
    expect(better({ effort: 'duration:power:1200', unit: 'W', compared_value: 250.6, compared_before: 242.4 })).toBe('9 W more than before')
    expect(better({ effort: 'longest:distance', unit: 'm', compared_value: 15_004, compared_before: 12_001 })).toBe('3.00 km longer than before')
    expect(better({ effort: 'longest:moving_time', unit: 's', compared_value: 3900, compared_before: 3000 })).toBe('15:00 longer than before')
    expect(better({ effort: 'most:climb', unit: 'm', compared_value: 512, compared_before: 490 })).toBe('22 m more than before')
    // 4.0 m/s is 4:10 /km, 3.9 m/s is 4:16 /km.
    expect(better({ effort: 'duration:grade_adjusted_speed:600', unit: 'm/s', compared_value: 4, compared_before: 3.9 })).toBe('0:06 /km faster than before')
    expect(better({ effort: 'duration:swim_speed:600', unit: 'm/s', compared_value: 1.25, compared_before: 1.0 })).toBe('0:20 /100 m faster than before')
  })

  it('says how many more records the workout holds', () => {
    expect(recordText(record, 0)).toBe('0:12 faster than before')
    expect(recordText(record, 1)).toBe('0:12 faster than before, and 1 more record')
    expect(recordText({ ...record, before_value: null }, 4)).toBe('your first, and 4 more records')
  })

  it('compares a pool swim on its race clock, and says when it can\'t', () => {
    expect(better({ sport: 'swim', effort: 'distance:400m', value: 320, race_clock_s: 335, compared_value: 335, compared_before: 350 }))
      .toBe('0:15 faster than before on the race clock')
    expect(better({ compared_value: null, compared_before: null })).toBe('a new best (its clock can’t be compared with the one before)')
  })

  it('has no difference for a first one, nor one that rounds away', () => {
    expect(better({ before_value: null, compared_value: null, compared_before: null })).toBe('your first')
    expect(better({ compared_value: 1498.4, compared_before: 1498.45 })).toBe('a hair better than before')
  })
})

describe('the streak and the notes', () => {
  it('reads the streak as the records page counts it', () => {
    const streak = { length: 14, first_day: '2026-01-26', last_day: '2026-05-03' }
    expect(streakText({ streak_weeks: streak, this_week_counts: false })).toBe('14 weeks in a row with a workout. This week doesn’t count yet.')
    expect(streakText({ streak_weeks: { ...streak, length: 1 }, this_week_counts: true })).toBe('1 week in a row with a workout.')
    expect(streakText({ streak_weeks: { length: 0, first_day: null, last_day: null }, this_week_counts: false })).toMatch(/^No streak right now/)
  })

  it('has a note only for what there is', () => {
    expect(homeNotes({ recordsToCheck: 0, syncFailing: false, withingsFailing: false })).toEqual([])
    expect(homeNotes({ recordsToCheck: 1, syncFailing: false, withingsFailing: false })).toEqual([{ key: 'records-check', href: '/records#check', text: 'Records of 1 workout' }])
    expect(homeNotes({ recordsToCheck: 1, syncFailing: true, withingsFailing: true }).map((note) => [note.href, note.text])).toEqual([
      ['/settings', 'The Garmin sync doesn’t work'], ['/settings', 'Withings doesn’t work'], ['/records#check', 'Records of 1 workout']])
    expect(lateNote(0)).toBeNull()
    expect(lateNote(2)).toEqual({ key: 'threshold-offers', href: '/thresholds', text: '2 threshold suggestions' })
  })
})
