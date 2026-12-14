import { describe, expect, it } from 'vitest'
import {
  CHECK_REASONS, CHECK_REASONS_SHORT, badgeText, badgeValue, checkNotice, checkedRecordText, clocksValue, distanceName, durationName, effortName, effortWords,
  placeText,
} from './records'

describe('a record entry in words', () => {
  it('names the engine\'s distances', () => {
    expect(['400m', '1k', '1mile', '5k', '10k', 'half_marathon', 'marathon', '100k', '1500m'].map(distanceName)).toEqual(
      ['400 m', '1 km', '1 mile', '5 km', '10 km', 'half marathon', 'marathon', '100 km', '1500 m'])
  })

  it('names durations and efforts', () => {
    expect([5, 60, 300, 1200, 3600, 5400].map(durationName)).toEqual(['5 s', '1 min', '5 min', '20 min', '1 h', '1.5 h'])
    expect(effortWords('duration:power:1200')).toEqual(['best', '20 min power'])
    expect(effortWords('duration:grade_adjusted_speed:300')).toEqual(['best', '5 min grade-adjusted pace'])
    expect(effortWords('longest:moving_time')).toEqual(['longest', 'time'])
    expect(effortWords('something:new')).toEqual(['best', 'something:new']) // never empty
  })

  it('says the rank at the time, all-time or in its year', () => {
    expect(badgeText({ effort: 'distance:5k', year: null, rank_at_time: 2 })).toBe('2nd best 5 km at the time')
    expect(badgeText({ effort: 'duration:power:1200', year: 2026, rank_at_time: 1 })).toBe('Best 20 min power of 2026 at the time')
    expect(badgeText({ effort: 'longest:distance', year: null, rank_at_time: 1 })).toBe('Longest distance at the time')
    expect(badgeText({ effort: 'most:climb', year: 2025, rank_at_time: 3 })).toBe('3rd most climbing of 2025 at the time')
    expect(badgeText({ effort: 'distance:1k', year: null, rank_at_time: 11 })).toBe('11th best 1 km at the time')
  })

  it('shows the value in its unit', () => {
    expect(badgeValue({ effort: 'distance:5k', value: 1351, unit: 's' })).toBe('22:31')
    expect(badgeValue({ effort: 'duration:power:1200', value: 230.4, unit: 'W' })).toBe('230 W')
    expect(badgeValue({ effort: 'duration:grade_adjusted_speed:300', value: 4, unit: 'm/s' })).toBe('4:10 /km')
    expect(badgeValue({ effort: 'duration:swim_speed:60', value: 1, unit: 'm/s' })).toBe('1:40 /100 m')
    expect(badgeValue({ effort: 'longest:distance', value: 42195, unit: 'm' })).toBe('42.20 km')
    expect(badgeValue({ effort: 'most:climb', value: 1234.4, unit: 'm' })).toBe('1,234 m')
  })
})

describe('a pool swim\'s two clocks (swim records fix)', () => {
  it('shows swim time and the race clock when the entry has both', () => {
    expect(clocksValue({ effort: 'distance:1500m', value: 1200, unit: 's', race_clock_s: 1260 })).toBe(
      'swim time 20:00; race clock 21:00')
    expect(clocksValue({ effort: 'distance:100m', value: 79.6, unit: 's', race_clock_s: 79.6 })).toBe(
      'swim time 1:20; race clock 1:20')
  })
  it('shows only the time when there is no race clock', () => {
    expect(clocksValue({ effort: 'distance:1500m', value: 1200, unit: 's', race_clock_s: null })).toBe('20:00')
    expect(clocksValue({ effort: 'distance:5k', value: 1351, unit: 's', race_clock_s: null })).toBe('22:31')
    expect(clocksValue({ effort: 'longest:distance', value: 42195, unit: 'm', race_clock_s: null })).toBe('42.20 km')
    expect(clocksValue({ effort: 'duration:swim_speed:60', value: 1, unit: 'm/s', race_clock_s: null })).toBe('1:40 /100 m')
  })
  it('never reads a race clock into a value that is not a time', () => {
    expect(clocksValue({ effort: 'longest:distance', value: 1500, unit: 'm', race_clock_s: 1260 })).toBe('1.50 km')
  })
})

describe('the records page\'s words (step 7c)', () => {
  it('names an effort as a heading', () => {
    expect(effortName('distance:5k')).toBe('5 km')
    expect(effortName('duration:power:1200')).toBe('20 min power')
    expect(effortName('longest:distance')).toBe('Longest distance')
    expect(effortName('most:climb')).toBe('Most climbing')
  })
  it('says an entry\'s place, all-time or in its year', () => {
    expect(placeText('distance:5k', 1, null)).toBe('Best 5 km')
    expect(placeText('distance:5k', 2, 2026)).toBe('2nd best 5 km of 2026')
    expect(placeText('longest:distance', 3, null)).toBe('3rd longest distance')
  })
})

describe('the check of the records (swim records fix, part 2)', () => {
  it('says each reason in his fixed words', () => {
    expect(CHECK_REASONS).toEqual({
      watch_distance: 'Pool distance from the watch, not its lengths',
      far_ahead: 'Far ahead of your next best',
    })
  })

  it('names a record it holds, its place, its value and the next best in the same unit', () => {
    const none = { place: 1, next_race_clock_s: null, reasons: [] }
    expect(checkedRecordText({ ...none, effort: 'distance:100m', value: 62, unit: 's', race_clock_s: null, next_value: 80 }))
      .toBe('100 m, record: 1:02; your next best 1:20')
    expect(checkedRecordText({ ...none, effort: 'distance:100m', value: 72, unit: 's', race_clock_s: 75, next_value: 80 }))
      .toBe('100 m, record: swim time 1:12; race clock 1:15; your next best 1:20')
    expect(checkedRecordText({ ...none, effort: 'longest:distance', value: 1740, unit: 'm', race_clock_s: null, next_value: null }))
      .toBe(`Longest distance, record: ${badgeValue({ effort: 'longest:distance', value: 1740, unit: 'm' })}`)
    expect(checkedRecordText({ ...none, effort: 'duration:swim_speed:60', value: 1.6, unit: 'm/s', race_clock_s: null, next_value: 1.25 }))
      .toBe(`1 min pace, record: ${badgeValue({ effort: 'duration:swim_speed:60', value: 1.6, unit: 'm/s' })}; your next best ${badgeValue({ effort: 'duration:swim_speed:60', value: 1.25, unit: 'm/s' })}`)
  })

  it('says the 2nd or 3rd place a workout holds, with no next best', () => {
    const place = { next_value: null, next_race_clock_s: null, reasons: ['watch_distance' as const] }
    expect(checkedRecordText({ ...place, place: 2, effort: 'distance:100m', value: 64, unit: 's', race_clock_s: null }))
      .toBe('100 m, 2nd: 1:04')
    expect(checkedRecordText({ ...place, place: 3, effort: 'distance:400m', value: 256, unit: 's', race_clock_s: null }))
      .toBe('400 m, 3rd: 4:16')
  })

  it('gives the next best both clocks when it is a pool swim with lengths (like with like)', () => {
    expect(checkedRecordText({
      effort: 'distance:400m', place: 1, value: 310, unit: 's', race_clock_s: null, next_value: 320, next_race_clock_s: 440,
      reasons: ['watch_distance', 'far_ahead'],
    })).toBe('400 m, record: 5:10; your next best swim time 5:20; race clock 7:20')
  })

  it('says the records are being worked out while they are, never "nothing left to check" then', () => {
    expect(checkNotice({ suspects: [], pending: true })).toBe('pending')
    expect(checkNotice({ suspects: [{}], pending: true })).toBe('pending')
    expect(checkNotice({ suspects: [], pending: false })).toBe('nothing')
    expect(checkNotice({ suspects: [{}], pending: false })).toBeNull()
  })

  it('says each record\'s own reasons in short words', () => {
    expect(CHECK_REASONS_SHORT).toEqual({ watch_distance: 'the watch\'s distance', far_ahead: 'far ahead' })
  })
})
