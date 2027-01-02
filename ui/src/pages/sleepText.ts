// The words and numbers of the page "Sleep" and of its card on Home, and what the chart draws: pure, so a test reads them.
// More and less, later and earlier; never good or bad, no score and no medical word.
import type { Sleep, SleepBeside, SleepLast, SleepMonthDays, SleepNight, SleepNow, SleepRemark, SleepUsual, SleepUsuals } from '../api/sleep'
import { SLEEP_COLOURS } from '../chart/colours'
import { NONE, addDays, daysFromTo, dayToUtcMs, formatDay, wallClock, type Day } from '../format/units'
import { plural } from './homeText'

export const RANGES = [
  { key: '30', label: '30 days', days: 30 },
  { key: '90', label: '90 days', days: 90 },
  { key: 'year', label: 'Year', days: null },
] as const
export type RangeKey = (typeof RANGES)[number]['key']

export function rangeKey(text: string | null): RangeKey {
  return RANGES.find((range) => range.key === text)?.key ?? '30'
}

/** "7 h 12 min", "45 min": whole minutes. */
export function hours(seconds: number | null): string {
  if (seconds === null) return NONE
  const minutes = Math.round(seconds / 60)
  const [h, m] = [Math.floor(minutes / 60), minutes % 60]
  return [h > 0 ? `${h} h` : '', m > 0 || h === 0 ? `${m} min` : ''].filter((part) => part !== '').join(' ')
}

/** "23:15 to 06:50", on the clock of the place he slept at. */
export function fromTo(part: Pick<SleepBeside, 'start' | 'end'>): string {
  return `${wallClock(part.start)} to ${wallClock(part.end)}`
}

/** A moment of a night as minutes from the midnight its day begins with: 23:15 the evening before is -45. */
export function minutesOf(moment: string, day: Day): number {
  const [h, m] = wallClock(moment).split(':').map(Number)
  return (dayToUtcMs(moment.slice(0, 10)) - dayToUtcMs(day)) / 60_000 + h * 60 + m
}

function clockOf(minutes: number): string {
  const of = ((Math.round(minutes) % 1440) + 1440) % 1440
  return `${String(Math.floor(of / 60)).padStart(2, '0')}:${String(of % 60).padStart(2, '0')}`
}

type Kind = 'length' | 'clock' | 'count' | 'tenth'
const STEP: Record<Kind, number> = { length: 60, clock: 1, count: 1, tenth: 0.1 } // what is shown is whole minutes, whole numbers, or tenths

function shownAs(kind: Kind, value: number): string {
  return kind === 'length' ? hours(value) : kind === 'clock' ? clockOf(value) : kind === 'tenth' ? value.toFixed(1) : String(Math.round(value))
}

/** A night's number next to the usual one: "as usual" inside the usual range, else how far it is from the middle one.
 * Compared as the numbers are shown. null: nothing is usual yet, or it wasn't measured. */
export function comparedText(kind: Kind, value: number | null, usual: SleepUsual | null): string | null {
  if (value === null || usual === null) return null
  const [now, low, middle, high] = [value, usual.low, usual.middle, usual.high].map((one) => Math.round(Number((one / STEP[kind]).toFixed(6))))
  if (now === middle || (now >= low && now <= high)) return 'as usual'
  const size = Math.abs(now - middle)
  const words = kind === 'clock' ? ['later', 'earlier'] : ['more', 'less']
  return `${kind === 'count' ? size : kind === 'tenth' ? (size / 10).toFixed(1) : hours(size * 60)} ${words[now > middle ? 0 : 1]} than usual`
}

/** "usually 22:50 to 23:40", or one number where both ends show the same. No line breaks inside "1 h 26 min". */
export function usuallyText(kind: Kind, usual: SleepUsual | null): string | null {
  if (usual === null) return null
  const [low, high] = [usual.low, usual.high].map((one) => shownAs(kind, one).replaceAll(' ', '\u00a0'))
  return `usually ${low === high ? low : `${low} to ${high}`}`
}

export type Fact = { key: string; name: string; value: string; compared: string | null; usually: string | null }

export function fact(key: string, name: string, kind: Kind, value: number | null, usual: SleepUsual | null, unit = ''): Fact | null {
  if (value === null) return null
  return { key, name, value: shownAs(kind, value) + unit, compared: comparedText(kind, value, usual), usually: usuallyText(kind, usual) }
}

export const there = (facts: (Fact | null)[]) => facts.filter((one) => one !== null)

/** When it began and ended. The night is there: its caller looked. */
export function times({ day, usual }: SleepLast, night: SleepNight): { began: Fact; ended: Fact } {
  return {
    began: fact('start', 'Began', 'clock', minutesOf(night.start, day.day), usual.start) as Fact,
    ended: fact('end', 'Ended', 'clock', minutesOf(night.end, day.day), usual.end) as Fact,
  }
}

/** The numbers every night shows, as far as they were measured. */
export function mainFacts(last: SleepLast, night: SleepNight): Fact[] {
  const { began, ended } = times(last, night)
  return there([
    began, ended,
    fact('wake_ups', 'Woke up in bed', 'count', night.wake_ups, last.usual.wake_ups, night.wake_ups === 1 ? ' time' : ' times'),
    fact('got_up', 'Got up', 'count', night.got_up, last.usual.got_up, night.got_up === 1 ? ' time' : ' times'),
    fact('heart_rate', 'Heart rate', 'count', night.heart_rate, last.usual.heart_rate, ' bpm'),
    fact('breathing', 'Breathing', 'count', night.breathing, last.usual.breathing, ' a minute'),
  ])
}

export function moreFacts({ usual }: SleepLast, night: SleepNight): Fact[] {
  return there([
    fact('to_sleep_s', 'Time to fall asleep', 'length', night.to_sleep_s, usual.to_sleep_s),
    fact('lowest_heart_rate', 'Lowest heart rate', 'count', night.lowest_heart_rate, usual.lowest_heart_rate, ' bpm'),
    fact('snoring_s', 'Snoring', 'length', night.snoring_s, usual.snoring_s),
    fact('hrv_start', 'Heart rate variability, start of the night', 'count', night.hrv_start, usual.hrv_start, ' ms'),
    fact('hrv_end', 'Heart rate variability, end of the night', 'count', night.hrv_end, usual.hrv_end, ' ms'),
  ])
}

export type StageKey = 'deep' | 'light' | 'rem' | 'awake'
export type Stage = Fact & { stage: StageKey; share: number }

/** The stages of a night, each with its share of the bar in per cent. Those not measured are left out. */
export function stages({ usual }: SleepLast, night: SleepNight): Stage[] {
  const all = [
    { stage: 'deep', name: 'Deep', key: 'deep_s' }, { stage: 'light', name: 'Light', key: 'light_s' },
    { stage: 'rem', name: 'REM', key: 'rem_s' }, { stage: 'awake', name: 'Awake', key: 'awake_s' },
  ] as const
  const whole = all.reduce((sum, { key }) => sum + (night[key] ?? 0), 0)
  return all.flatMap(({ stage, name, key }) => {
    const said = fact(key, name, 'length', night[key], usual[key])
    return said === null || whole === 0 ? [] : [{ ...said, stage, share: (100 * (night[key] ?? 0)) / whole }]
  })
}

/** "The night to Mon 21 Dec 2026", or "Last night". */
export function nightName(day: Day, today: Day): string {
  return day === today ? 'Last night' : `The night to ${formatDay(day)}`
}

/** Why there is nothing to compare with yet. */
export function noUsualText(usual: SleepUsuals): string | null {
  return usual.asleep_s !== null ? null : 'What is usual for you shows here once there are 7 nights before one.'
}

// ---- the line about the night shown: what was unusual in it

function farText({ sign, by }: NonNullable<SleepRemark['far']>[number]): string {
  const size = Math.abs(by)
  if (sign === 'asleep_s') return `slept ${hours(size).replaceAll(' ', '\u00a0')} ${by > 0 ? 'more' : 'less'}`
  return sign === 'heart_rate' ? `heart rate ${size} ${by > 0 ? 'higher' : 'lower'}` : `breathing ${size} a minute ${by > 0 ? 'faster' : 'slower'}`
}

/** "Unusual for you: slept 1 h 20 min less, heart rate 6 higher. Two hard days before it." The differences are those
 * `comparedText` names. What was there, never that one caused the other. */
export function remarkText({ nights, nights_needed: needed, far, hard_days: hard }: SleepRemark): string {
  if (far === null) {
    return `There ${nights === 0 ? 'are no nights' : nights === 1 ? 'is 1 night' : `are ${nights} nights`} to compare this one with. From ${needed} on, this line says what was unusual for you.`
  }
  if (far.length === 0) return 'Nothing unusual for you.'
  return `Unusual for you: ${far.map(farText).join(', ')}.${hard === 0 ? '' : hard === 1 ? ' A hard day before it.' : ' Two hard days before it.'}`
}

/** What the page says about last night when it isn't here; null: it is. `any`: the page shows a night all the same. */
export function situationText(now: SleepNow, any: boolean): string | null {
  switch (now.situation) {
    case 'waiting':
      return now.running ? 'Last night isn’t here yet. The app is asking Withings for it now.'
        : 'Last night isn’t here yet. The mat sends it some time after you get up. Opening this page asks for it again, at most every 30 minutes.'
    case 'none':
      return !any ? 'There is no night yet, only sleep in the day.'
        : now.running ? 'No night for today has come yet. The app is asking Withings for it now.' : 'No night for today has come from Withings.'
    case 'first':
      return now.running ? 'Your nights are being fetched from Withings now.' : 'Your nights have not been fetched from Withings yet. That comes with the next fetch.'
    case 'never':
      return 'Withings is connected, and has no nights of a sleep mat. The first one shows here the morning after.'
    case 'refused':
      return 'Withings doesn’t let the app read your sleep: that permission was left out when you signed in.'
    case 'not_connected':
      return any ? 'Withings is not connected, so no new nights come.' : 'The nights come from a Withings sleep mat.'
    default:
      return null
  }
}

// ---- the list

export function nightLine(night: SleepNight): string {
  const heart = night.heart_rate === null ? '' : `${Math.round(night.heart_rate)} bpm`
  const woke = night.wake_ups === null ? '' : night.wake_ups === 0 ? 'no wake-ups' : plural(night.wake_ups, 'wake-up')
  const up = night.got_up === null || night.got_up === 0 ? '' : `got up ${['', 'once', 'twice'][night.got_up] ?? `${night.got_up} times`}`
  return [woke, up, heart].filter((part) => part !== '').join(', ')
}

/** Another sleep of the day: a nap, or one that is too long or too early to be called that. */
export function besideText(one: SleepBeside): string {
  return `${one.nap ? 'Nap' : 'Also slept'} ${fromTo(one)}, ${hours(one.asleep_s)} asleep`
}

/** The month shown (the one asked for when it has a night, else the newest), and its neighbours that have one. */
export function monthOf(months: Sleep['months'], asked: string | null): { month: string | null; earlier: string | null; later: string | null } {
  const found = months.findIndex((one) => one.month === asked)
  const at = found < 0 ? 0 : found
  return { month: months[at]?.month ?? null, earlier: months[at + 1]?.month ?? null, later: at > 0 ? months[at - 1].month : null }
}

/** The months that have a night, by year, both newest first as they come: the choices of the picker. */
export function monthsByYear(months: Sleep['months']): { year: string; months: string[] }[] {
  const years = new Map<string, string[]>()
  for (const { month } of months) years.set(month.slice(0, 4), [...(years.get(month.slice(0, 4)) ?? []), month])
  return [...years].map(([year, of]) => ({ year, months: of }))
}

/** "24 nights, 6 h 58 min asleep on average": of a month's list. */
export function monthText({ days }: Pick<SleepMonthDays, 'days'>): string | null {
  const nights = days.flatMap(({ night }) => night === null ? [] : [night.asleep_s])
  if (nights.length === 0) return null
  return `${plural(nights.length, 'night')}, ${hours(nights.reduce((sum, one) => sum + one, 0) / nights.length)} asleep on average`
}

// ---- the chart

/** A bar of each: a day, or over a year a week (its nights' average, and its load added up). */
export type Shown = { weekly: boolean; days: Day[]; asleep: (number | null)[]; load: (number | null)[]; nights: number[] }

const WEEKS = 52

/** The bars of a range: the day each begins with, and the places in the page's lists (a day an entry) that it holds. */
export function eachRange(page: Pick<Sleep, 'today' | 'first'>, count: number, range: RangeKey): { weekly: boolean; days: Day[]; of: number[][] } {
  const length = RANGES.find((found) => found.key === range)?.days ?? null
  if (length !== null) {
    const of = Array.from({ length: Math.min(length, count) }, (_, i) => [Math.max(count - length, 0) + i])
    return { weekly: false, days: of.map(([i]) => addDays(page.first, i)), of }
  }
  const sinceMonday = (dayToUtcMs(page.today) / 86_400_000 + 3) % 7 // day 0, 1 Jan 1970, was a Thursday
  const monday = addDays(page.today, -sinceMonday - 7 * (WEEKS - 1))
  const start = daysFromTo(page.first, monday) - 1
  const weeks = Array.from({ length: WEEKS }, (_, week) => week)
  return {
    weekly: true, days: weeks.map((week) => addDays(monday, 7 * week)),
    of: weeks.map((week) => Array.from({ length: 7 }, (_, i) => start + 7 * week + i).filter((i) => i < count)),
  }
}

export const sum = (list: number[]) => list.reduce((all, one) => all + one, 0)

export function shown(page: Pick<Sleep, 'today' | 'first' | 'asleep_s' | 'load'>, range: RangeKey): Shown {
  const { weekly, days, of } = eachRange(page, page.asleep_s.length, range)
  const there_ = (list: (number | null)[]) => of.map((places) => places.map((i) => list[i]).filter((one) => one !== null))
  const [nights, loads] = [there_(page.asleep_s), there_(page.load)]
  return {
    weekly, days, nights: nights.map((week) => week.length),
    asleep: nights.map((week) => week.length === 0 ? null : sum(week) / week.length),
    load: loads.map((week) => week.length === 0 ? null : sum(week)),
  }
}

/** What a chart of the nights draws: two rows of bars on the same days, an axis each. */
export type Plots = {
  of: 'mat' | 'machine'
  days: Day[]
  top: Plot
  bottom: Plot
  label: string // for a screen reader
  says: (i: number) => string // of one bar
}
export type Plot = { name: string; colour: string; bars: (number | null)[] }

export function sleepPlots(data: Shown): Plots {
  return {
    of: 'mat', days: data.days, says: (i) => barText(data, i),
    top: { name: data.weekly ? 'Hours asleep a night, average of the week' : 'Hours asleep', colour: SLEEP_COLOURS.asleep, bars: data.asleep.map(inHours) },
    bottom: { name: data.weekly ? 'Training load of the week' : 'Training load of the day', colour: SLEEP_COLOURS.load, bars: data.load },
    label: data.weekly ? 'Your sleep, week by week, with the training load of each week under it'
      : 'Your sleep, night by night, with the training load of each day under it',
  }
}

export const inHours = (seconds: number | null) => seconds === null ? null : seconds / 3600

/** What the chart says of one bar. */
export function barText(data: Shown, i: number): string {
  const [asleep, load] = [data.asleep[i], data.load[i]]
  const slept = asleep === null ? 'No night' : `Asleep: ${hours(asleep)}${data.weekly ? ` a night (${plural(data.nights[i], 'night')})` : ''}`
  return `${data.weekly ? 'Week of ' : ''}${formatDay(data.days[i])}\n${slept}\nTraining load: ${load === null ? NONE : Math.round(load)}`
}
