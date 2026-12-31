// The words and numbers of a night's own view (SleepNight.tsx), of the machine's line in the month's list, and what the
// machine's two charts draw: pure, so a test reads them. More and less, never good or bad, no goal and no advice.
import type { Sleep, SleepEvent, SleepLine, SleepMachineNight, SleepMachineShort, SleepMonthDays, SleepOneNight } from '../api/sleep'
import { SLEEP_COLOURS } from '../chart/colours'
import { formatDay, wallClock, wallClockSeconds, type Day } from '../format/units'
import { plural } from './homeText'
import { eachRange, fact, hours, inHours, sum, there, type Fact, type Plots, type RangeKey } from './sleepText'

export type EventKind = SleepEvent['kind']

export const KIND_NAMES: Record<EventKind, string> = {
  obstructive_apnea: 'Obstructive apnea', central_apnea: 'Central apnea', apnea: 'Apnea, kind not known', hypopnea: 'Hypopnea', arousal: 'Arousal',
}

const tenth = (value: number) => value.toFixed(1)

/** "Machine: 7 h 5 min, 2.1 events an hour": a night in the list. */
export function machineLine(night: SleepMachineShort): string {
  return `Machine: ${hours(night.use_s)}, ${eventsText(night)}`
}

export function eventsText({ per_hour }: SleepMachineShort): string {
  return per_hour === null ? 'not everything of it could be read' : `${tenth(per_hour)} events an hour`
}

/** "The machine: 25 nights, 6 h 58 min with the mask on on average": of a month's list. */
export function machineMonthText({ days }: Pick<SleepMonthDays, 'days'>): string | null {
  const used = days.flatMap(({ machine }) => machine === null ? [] : [machine.use_s])
  if (used.length === 0) return null
  return `Machine: ${plural(used.length, 'night')}, on average ${hours(sum(used) / used.length)} with the mask on`
}

/** The machine's numbers of a night, next to what is usual; how long the mask was on stands above them. */
export function machineFacts(night: SleepMachineNight): Fact[] {
  const { usual } = night
  return there([
    fact('put_on', 'Mask put on', 'count', night.put_on, usual.put_on, night.put_on === 1 ? ' time' : ' times'),
    fact('per_hour', 'Events an hour', 'tenth', night.per_hour, usual.per_hour),
    fact('leak_median', 'Leak, half the time below', 'tenth', night.leak_median, usual.leak_median, ' l/min'),
    fact('leak_95', 'Leak, 95 % of the time below', 'tenth', night.leak_95, usual.leak_95, ' l/min'),
  ])
}

/** Why a night has no events an hour, and whose its hours are when recordings are missing. */
export function notWholeText(night: SleepMachineNight): string | null {
  if (night.whole) return null
  const own = night.machine_per_hour === null ? '' : ` The machine’s own number is ${tenth(night.machine_per_hour)} an hour.`
  const hours_ = night.read_s === null ? '' : ` So is the time with the mask on: the recordings that could be read have ${hours(night.read_s)} of it.`
  return `Not everything of this night could be read from the card. There may have been more events than the ones shown, so the app doesn’t work out how many an hour.${own}${
    night.machine_per_hour === null ? hours_.replace('So is the time with the mask on', 'The time with the mask on is the machine’s own') : hours_}`
}

/** "23:21 to 02:21, 02:31 to 06:31": each time the mask was on. */
export function maskTimes(spans: SleepLine['mask']): string {
  return spans.map(fromToOf).join(', ')
}

const fromToOf = ({ start, end }: { start: string; end: string }) => `${wallClock(start)} to ${wallClock(end)}`

/** Two recordings at once: the machine's clock was set in between. */
export function overlapText({ overlap }: SleepMachineNight): string | null {
  return overlap ? 'Two recordings of this night lie over each other, which can’t be: the machine’s clock was probably set in between. The hours count both, but the times of one of them are off.' : null
}

/** The card ends with a nap, before the night it counts to. */
export function beforeText({ before_the_night }: SleepMachineNight): string | null {
  return before_the_night ? 'This is the last there is on the card, and it is from the afternoon before: the card was probably copied before this night. The next copy brings the rest.' : null
}

/** What is not on the line: a nap in the afternoon before, with its events, or events alone when their recording is lost. */
export function apartText({ apart, events }: SleepMachineNight, { mask }: Pick<SleepLine, 'mask'>): string | null {
  const there_ = events.filter((one) => one.at_s === null).length
  if (apart.length === 0) return there_ === 0 ? null : `${plural(there_, 'event')} ${there_ === 1 ? 'was' : 'were'} too far away to be on the line.`
  return `The mask was ${mask.length === 0 ? '' : 'also '}on from ${apart.map(fromToOf).join(' and from ')}, too far away to be on the line. That counts in the machine’s numbers${
    there_ === 0 ? '' : `, with ${plural(there_, 'event')}`}.`
}

export type Bar = { left: number; width: number; key: string; title: string; pale?: boolean }
export type Row = { key: string; name: string; says: string; usually: string | null; bars: Bar[] }

/** The rows of the time line: the time in bed (paler until he fell asleep), the mask, and each kind of event there was. In
 * per cent of the line. Only the time in bed when the mask was on, and every event, far from it. */
export function rows(line: SleepLine, night: SleepMachineNight): Row[] {
  const share = (seconds: number) => (100 * seconds) / line.length_s
  const bar = (key: string, at_s: number, length_s: number, title: string, pale = false): Bar =>
    ({ key, left: share(at_s), width: share(length_s), title, ...(pale ? { pale } : {}) })
  const out: Row[] = []
  if (line.in_bed.length > 0) {
    const asleep = line.asleep_at_s ?? 0
    const [first, last] = [line.in_bed[0], line.in_bed[line.in_bed.length - 1]]
    out.push({
      key: 'in_bed', name: 'In bed', usually: null,
      says: `${fromToOf({ start: first.start, end: last.end })}${line.asleep_at === null ? '' : `, asleep from ${wallClock(line.asleep_at)}`}`,
      bars: line.in_bed.flatMap((one, i) => {
        const end = one.at_s + one.length_s
        const from = Math.min(Math.max(one.at_s, asleep), end)
        return [
          ...(from > one.at_s ? [bar(`awake-${i}`, one.at_s, from - one.at_s, 'In bed, before falling asleep', true)] : []),
          ...(end > from ? [bar(`bed-${i}`, from, end - from, fromToOf(one))] : []),
        ]
      }),
    })
  }
  if (line.mask.length > 0) {
    const off = line.mask.reduce((latest, one) => one.at_s + one.length_s > latest.at_s + latest.length_s ? one : latest)
    out.push({
      key: 'mask', name: 'Mask on', says: `${fromToOf({ start: line.mask[0].start, end: off.end })}${line.mask.length > 1 ? `, ${line.mask.length} times` : ''}`,
      usually: null, bars: line.mask.map((one, i) => bar(`mask-${i}`, one.at_s, one.length_s, fromToOf(one))),
    })
  } else if (night.events.every((one) => one.at_s === null)) return out
  for (const { kind, events, per_hour, counted } of night.kinds) {
    if (events === 0) continue
    const usual = night.usual[kind]
    const [low, high] = usual === null ? ['', ''] : [tenth(usual.low), tenth(usual.high)]
    out.push({
      key: kind, name: `${KIND_NAMES[kind]}${counted ? '' : ' (not counted)'}`,
      says: `${events}${per_hour === null ? '' : `, ${tenth(per_hour)} an hour`}`,
      usually: usual === null || per_hour === null ? null : `usually ${low === high ? low : `${low} to ${high}`}`,
      bars: night.events.flatMap((one, i) => one.kind !== kind || one.at_s === null ? []
        : [bar(`${kind}-${i}`, one.at_s, one.length_s, eventText(one))]),
    })
  }
  return out
}

/** "00:27:49, 21 s" */
export function eventText({ start, length_s }: SleepEvent): string {
  return `${wallClockSeconds(start)}, ${length_s} s`
}

/** The counted kinds there were none of. null: there was some of each, the night isn't whole, or the line has no events. */
export function noneOfText({ kinds, whole }: SleepMachineNight, { mask }: Pick<SleepLine, 'mask'>): string | null {
  const none = kinds.filter((one) => one.counted && one.events === 0).map(({ kind }) => KIND_NAMES[kind].toLowerCase())
  if (!whole || mask.length === 0 || none.length === 0) return null
  return `None of: ${none.join('; ')}.`
}

/** Which hours have their name under the line: at most a dozen on a wide screen, half a dozen on a phone. */
export function hourLabels({ hours: all }: SleepLine): { at_s: number; clock: string; shown: 'always' | 'wide' | 'never' }[] {
  const [wide, narrow] = [12, 6].map((most) => Math.ceil(all.length / most))
  const phone = Math.ceil(narrow / wide) * wide // every hour a phone names, a wide screen names too
  return all.map((one, i) => ({ ...one, shown: i % phone === 0 ? 'always' : i % wide === 0 ? 'wide' : 'never' }))
}

const minutesOff = (seconds: number, before: string, after: string, same: string) => {
  const minutes = Math.round(Math.abs(seconds) / 60)
  return minutes === 0 ? same : `${hours(minutes * 60)} ${seconds > 0 ? after : before}`
}

/** How far the two are from each other: no word on which is right. */
export function agreeText({ on_after_s, off_before_s }: SleepMachineNight): string | null {
  if (on_after_s === null || off_before_s === null) return null
  return `This night the mask went on ${minutesOff(on_after_s, 'before the mat has you in bed', 'after the mat has you in bed', 'just when the mat has you in bed')
  }, and came off for the last time ${minutesOff(off_before_s, 'after the mat has you up', 'before the mat has you up', 'just when the mat has you up')}.`
}

/** Why one of the two is missing; null: neither is, or he has none of its nights to miss one of. */
export function missingText({ day, today, mat, machine, mat_since, machine_until, unreadable }: SleepOneNight): string | null {
  if (mat?.day.night == null) {
    if (unreadable > 0) return 'Some of the mat’s nights are stored but can’t be read. This may be one of them.'
    return mat_since !== null && day >= mat_since ? `The mat has no night for this day${day >= today ? ' yet' : ''}.` : null
  }
  if (machine !== null || machine_until === null) return null
  return day > machine_until ? `The machine’s nights are here up to ${formatDay(machine_until)}. The next copy of its card brings the ones since.`
    : 'The machine has no recording of this night.'
}

// ---- looking back

/** The machine's bars: a day each, or over a year a week (the nights' average; the events of all its hours). */
export type MachineShown = { weekly: boolean; days: Day[]; mask: (number | null)[]; perHour: (number | null)[]; nights: number[] }

export function machineShown(page: Pick<Sleep, 'today' | 'first'> & { machine: NonNullable<Sleep['machine']> }, range: RangeKey): MachineShown {
  const { mask_s: mask, per_hour: perHour } = page.machine
  const { weekly, days, of } = eachRange(page, mask.length, range)
  const each = of.map((places) => {
    const used = places.flatMap((i) => mask[i] === null || mask[i] === undefined ? [] : [mask[i]])
    const whole = places.flatMap((i) => mask[i] == null || perHour[i] == null ? [] : [{ use: mask[i], events: perHour[i] * mask[i] }])
    return {
      nights: used.length, mask: used.length === 0 ? null : sum(used) / used.length,
      perHour: whole.length === 0 ? null : sum(whole.map((one) => one.events)) / sum(whole.map((one) => one.use)),
    }
  })
  return { weekly, days, nights: each.map((one) => one.nights), mask: each.map((one) => one.mask), perHour: each.map((one) => one.perHour) }
}

export function machineBarText(data: MachineShown, i: number): string {
  const [mask, perHour] = [data.mask[i], data.perHour[i]]
  const day = `${data.weekly ? 'Week of ' : ''}${formatDay(data.days[i])}`
  if (mask === null) return `${day}\nNo night with the machine`
  return `${day}\nMask on: ${hours(mask)}${data.weekly ? ` a night (${plural(data.nights[i], 'night')})` : ''}\nEvents an hour: ${
    perHour === null ? 'not everything could be read' : tenth(perHour)}`
}

export function machinePlots(data: MachineShown): Plots {
  return {
    of: 'machine', days: data.days, says: (i) => machineBarText(data, i),
    top: { name: data.weekly ? 'Hours with the mask on a night, average of the week' : 'Hours with the mask on', colour: SLEEP_COLOURS.mask, bars: data.mask.map(inHours) },
    bottom: { name: data.weekly ? 'Events an hour, over the week' : 'Events an hour', colour: SLEEP_COLOURS.load, bars: data.perHour },
    label: `Your nights with the machine, ${data.weekly ? 'week by week' : 'one by one'}: the hours with the mask on, and under them the events an hour`,
  }
}
