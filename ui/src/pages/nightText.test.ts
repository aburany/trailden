import { describe, expect, it } from 'vitest'
import type { SleepLine, SleepMachineNight, SleepOneNight } from '../api/sleep'
import { isDay, wallClockSeconds } from '../format/units'
import {
  agreeText, apartText, beforeText, eventText, hourLabels, machineBarText, machineFacts, machineLine, machineMonthText, machineShown, maskTimes, missingText,
  noneOfText, notWholeText, overlapText, rows,
} from './nightText'

const at = (clock: string) => `2026-12-${clock > '12' ? '19' : '20'}T${clock}:00+01:00`
const span = (at_s: number, length_s: number, from: string, to: string) => ({ at_s, length_s, start: at(from), end: at(to) })
const of = (low: number, middle: number, high: number) => ({ low, middle, high, nights: 28 })
const LINE: SleepLine = {
  start: at('23:00'), length_s: 36_000, hours: Array.from({ length: 11 }, (_, i) => ({ at_s: 3600 * i, clock: `${String((23 + i) % 24).padStart(2, '0')}:00` })),
  in_bed: [span(600, 28_500, '23:10', '07:05')], asleep_at_s: 1_800, asleep_at: at('23:30'),
  mask: [span(1_290, 10_800, '23:21', '02:21'), span(12_690, 14_400, '02:31', '06:31')],
}
const NIGHT: SleepMachineNight = {
  use_s: 25_200, per_hour: 2.1, whole: true, read_s: null, overlap: false, before_the_night: false, put_on: 2, machine_per_hour: 2.2, leak_median: 1.2, leak_95: 14.4, on_after_s: 690, off_before_s: 2_010, apart: [],
  kinds: [
    { kind: 'obstructive_apnea', counted: true, events: 1, per_hour: 0.1 }, { kind: 'central_apnea', counted: true, events: 0, per_hour: 0 },
    { kind: 'apnea', counted: true, events: 0, per_hour: 0 }, { kind: 'hypopnea', counted: true, events: 1, per_hour: 0.1 },
    { kind: 'arousal', counted: false, events: 1, per_hour: 0.1 }],
  events: [
    { kind: 'hypopnea', start: '2026-12-20T00:27:49+01:00', length_s: 21, at_s: 5_269 }, { kind: 'arousal', start: '2026-12-20T00:29:41+01:00', length_s: 9, at_s: 5_381 },
    { kind: 'obstructive_apnea', start: '2026-12-19T14:00:00+01:00', length_s: 12, at_s: null }],
  usual: {
    use_s: null, put_on: of(1, 2, 3), per_hour: of(1, 1.4, 1.9), leak_median: null, leak_95: of(10, 14.4, 20), obstructive_apnea: null, central_apnea: null, apnea: null,
    hypopnea: of(0.4, 0.5, 0.9), arousal: null,
  },
}
const NOT_WHOLE: SleepMachineNight = { ...NIGHT, whole: false, per_hour: null, kinds: NIGHT.kinds.map((one) => ({ ...one, per_hour: null })) }

describe('the machine in the list', () => {
  it('is a line of its own', () => {
    expect(machineLine({ use_s: 25_500, per_hour: 2.1 })).toBe('Machine: 7 h 5 min, 2.1 events an hour')
    expect(machineLine({ use_s: 25_500, per_hour: null })).toBe('Machine: 7 h 5 min, not everything of it could be read')
    const day = { day: '2026-12-20', night: null, naps: [] }
    expect(machineMonthText({ days: [{ ...day, machine: { use_s: 25_200, per_hour: 1 } }, { ...day, machine: { use_s: 21_600, per_hour: null } }, { ...day, machine: null }] }))
      .toBe('Machine: 2 nights, on average 6 h 30 min with the mask on')
    expect(machineMonthText({ days: [{ ...day, machine: null }] })).toBeNull()
  })
})

describe('the machine’s numbers of a night', () => {
  it('stand next to the usual, in tenths', () => {
    expect(machineFacts(NIGHT).map(({ key, value, compared, usually }) => [key, value, compared, usually])).toEqual([
      ['put_on', '2 times', 'as usual', 'usually 1 to 3'], ['per_hour', '2.1', '0.7 more than usual', 'usually 1.0 to 1.9'],
      ['leak_median', '1.2 l/min', null, null], ['leak_95', '14.4 l/min', 'as usual', 'usually 10.0 to 20.0']])
    expect(notWholeText(NIGHT)).toBeNull()
  })

  it('have no events an hour when not everything could be read, and say why', () => {
    expect(machineFacts(NOT_WHOLE).map(({ key }) => key)).toEqual(['put_on', 'leak_median', 'leak_95'])
    expect(notWholeText(NOT_WHOLE)).toMatch(/^Not everything of this night could be read.* The machine’s own number is 2\.2 an hour\.$/)
    expect(notWholeText({ ...NOT_WHOLE, machine_per_hour: null })).not.toContain('own number')
    expect(notWholeText({ ...NOT_WHOLE, read_s: 10_800 })).toMatch(
      /own number is 2\.2 an hour\. So is the time with the mask on: the recordings that could be read have 3 h of it\.$/)
    expect(notWholeText({ ...NOT_WHOLE, machine_per_hour: null, read_s: 10_800 })).toMatch(
      /how many an hour\. The time with the mask on is the machine’s own: the recordings that could be read have 3 h of it\.$/)
    expect(machineFacts({ ...NOT_WHOLE, read_s: 10_800, put_on: null }).map(({ key }) => key)).toEqual(['leak_median', 'leak_95'])
    expect(rows(LINE, NOT_WHOLE).map(({ says, usually }) => [says, usually]).slice(2)).toEqual([['1', null], ['1', null], ['1', null]])
    expect(noneOfText(NOT_WHOLE, LINE)).toBeNull()
  })

  it('say when the mask was on, and what is not on the line', () => {
    expect(maskTimes(LINE.mask)).toBe('23:21 to 02:21, 02:31 to 06:31')
    expect(apartText({ ...NIGHT, events: [] }, LINE)).toBeNull()
    expect(apartText(NIGHT, LINE)).toBe('1 event was too far away to be on the line.') // its recording is lost
    expect(apartText({ ...NIGHT, events: [...NIGHT.events, NIGHT.events[2]] }, LINE)).toBe('2 events were too far away to be on the line.')
    const nap = { ...NIGHT, apart: [{ start: '2026-12-19T14:00:00+01:00', end: '2026-12-19T14:40:00+01:00' }] }
    expect(apartText(nap, LINE)).toBe(
      'The mask was also on from 14:00 to 14:40, too far away to be on the line. That counts in the machine’s numbers, with 1 event.')
    const inBed = { ...LINE, mask: [] } // no mask at night: the line is the time in bed alone
    expect(apartText(nap, inBed)).toMatch(/^The mask was on from 14:00 to 14:40, too far away/)
    expect(rows(inBed, { ...nap, events: nap.events.map((one) => ({ ...one, at_s: null })) }).map(({ key }) => key)).toEqual(['in_bed'])
    expect(rows(inBed, nap).map(({ key }) => key)).toEqual(['in_bed', 'obstructive_apnea', 'hypopnea', 'arousal']) // the night's recordings are lost
    expect(noneOfText(nap, inBed)).toBeNull()
  })

  it('say when the card ends before the night', () => {
    expect(beforeText(NIGHT)).toBeNull()
    expect(beforeText({ ...NIGHT, before_the_night: true })).toContain('The next copy brings the rest.')
  })

  it('say when two recordings lie over each other', () => {
    expect(overlapText(NIGHT)).toBeNull()
    expect(overlapText({ ...NIGHT, overlap: true })).toContain('the machine’s clock was probably set in between')
  })
})

describe('the time line', () => {
  it('has a row for the bed, the mask and each kind there was', () => {
    const found = rows(LINE, NIGHT)
    expect(found.map(({ key, says, bars }) => [key, says, bars.length])).toEqual([
      ['in_bed', '23:10 to 07:05, asleep from 23:30', 2], ['mask', '23:21 to 06:31, 2 times', 2], ['obstructive_apnea', '1, 0.1 an hour', 0],
      ['hypopnea', '1, 0.1 an hour', 1], ['arousal', '1, 0.1 an hour', 1]])
    expect(found[0].bars.map(({ left, width, pale }) => [left, width, pale ?? false])).toEqual([[600 / 360, 1200 / 360, true], [5, 27_300 / 360, false]])
    expect(found[3].bars[0]).toMatchObject({ left: 5_269 / 360, width: 21 / 360, title: '00:27:49, 21 s' })
    expect(found[4].name).toBe('Arousal (not counted)')
    expect(noneOfText(NIGHT, LINE)).toBe('None of: central apnea; apnea, kind not known.')
  })

  it('stands without the mat, and without the moment he fell asleep', () => {
    expect(rows({ ...LINE, in_bed: [], asleep_at_s: null, asleep_at: null }, NIGHT)[0].key).toBe('mask')
    const [bed] = rows({ ...LINE, asleep_at_s: null, asleep_at: null }, NIGHT)
    expect([bed.says, bed.bars.length]).toEqual(['23:10 to 07:05', 1])
  })

  it('names few enough hours for a phone, and those on a wide screen too', () => {
    for (const count of [1, 5, 8, 11, 13, 19, 26]) {
      const all = hourLabels({ ...LINE, hours: Array.from({ length: count }, (_, i) => ({ at_s: 3600 * i, clock: '' })) })
      expect(all.filter((one) => one.shown === 'always').length).toBeLessThanOrEqual(6)
      expect(all.filter((one) => one.shown !== 'never').length).toBeLessThanOrEqual(12)
    }
  })

  it('reads an event’s clock to the second, and takes only a real day', () => {
    expect(eventText(NIGHT.events[0])).toBe('00:27:49, 21 s')
    expect(() => wallClockSeconds('2026-12-20')).toThrow()
    expect(['2026-12-29', '2026-02-30', '0001-01-01', '2026-12', '', null].map(isDay)).toEqual([true, false, false, false, false, false])
  })
})

describe('the two together', () => {
  it('says how far they are from each other, and not which is right', () => {
    expect(agreeText(NIGHT)).toBe('This night the mask went on 12 min after the mat has you in bed, and came off for the last time 34 min before the mat has you up.')
    expect(agreeText({ ...NIGHT, on_after_s: -3_900, off_before_s: 20 })).toBe(
      'This night the mask went on 1 h 5 min before the mat has you in bed, and came off for the last time just when the mat has you up.')
    expect(agreeText({ ...NIGHT, on_after_s: null })).toBeNull()
  })

  it('says what is missing, and nothing about a thing he doesn’t have', () => {
    const night = {} as NonNullable<SleepOneNight['mat']>['day']['night']
    const mat = { day: { day: '2026-12-20', night, naps: [] } } as unknown as SleepOneNight['mat']
    const both: SleepOneNight = { day: '2026-12-20', today: '2026-12-20', mat, machine: NIGHT, line: LINE, mat_since: '2025-01-01', machine_until: '2026-12-20', unreadable: 0 }
    expect(missingText(both)).toBeNull()
    expect(missingText({ ...both, machine: null, machine_until: null })).toBeNull()
    expect(missingText({ ...both, machine: null, machine_until: '2026-12-10' })).toBe(
      'The machine’s nights are here up to Thu 10 Dec 2026. The next copy of its card brings the ones since.')
    expect(missingText({ ...both, machine: null, machine_until: '2026-12-29' })).toBe('The machine has no recording of this night.')
    expect(missingText({ ...both, mat: null, mat_since: null })).toBeNull()
    expect(missingText({ ...both, mat: null, mat_since: '2027-01-01' })).toBeNull()
    expect(missingText({ ...both, mat: null })).toBe('The mat has no night for this day yet.') // it may still be on its way
    expect(missingText({ ...both, mat: null, today: '2026-12-21' })).toBe('The mat has no night for this day.')
    expect(missingText({ ...both, mat: null, unreadable: 2 })).toContain('can’t be read')
  })

  it('never calls a number good or bad', () => {
    const all = JSON.stringify([rows(LINE, NIGHT), machineFacts(NIGHT), notWholeText(NOT_WHOLE), agreeText(NIGHT), noneOfText(NIGHT, LINE)])
    expect(all).not.toMatch(/\b(good|bad|better|worse|poor|healthy|score|normal|wrong|too (little|much))\b/i)
  })
})

describe('the machine’s chart', () => {
  const page = {
    today: '2026-12-20', first: '2025-12-21',
    machine: {
      latest: '2026-12-19', mask_s: Array.from({ length: 365 }, (_, i) => i === 364 ? null : i % 2 === 0 ? 14_400 : 28_800),
      per_hour: Array.from({ length: 365 }, (_, i) => i === 364 || i === 363 ? null : i % 2 === 0 ? 3 : 1.5),
    },
  }

  it('has a bar a night', () => {
    const month = machineShown(page, '30')
    expect([month.days.length, month.days.at(-1), month.mask.slice(-3), month.perHour.slice(-3)]).toEqual([30, '2026-12-20', [14_400, 28_800, null], [3, null, null]])
    expect(machineBarText(month, 29)).toBe('Sun 20 Dec 2026\nNo night with the machine')
    expect(machineBarText(month, 28)).toBe('Sat 19 Dec 2026\nMask on: 8 h\nEvents an hour: not everything could be read')
  })

  it('has a bar a week over a year: the events of all its hours, not the average of the nights’ numbers', () => {
    const year = machineShown(page, 'year')
    // The last week, Mon 14 to Sun 20 December: 4, 8, 4, 8, 4, 8 hours and none; the last 8 are not whole.
    expect([year.mask.length, year.nights.at(-1), year.mask.at(-1), year.perHour.at(-1)]).toEqual([52, 6, 21_600, (12 + 12 + 12 + 12 + 12) / 28])
    expect(machineBarText(year, 51)).toBe('Week of Mon 14 Dec 2026\nMask on: 6 h a night (6 nights)\nEvents an hour: 2.1')
  })
})
