// How a record entry reads on a page (step 7b): "2nd best 5 km", "Best 20 min power of 2026", "Longest distance" (as it
// stood at the time: the page says that once, over them all); and on the records page (step 7c): an effort's name ("5 km", "20 min
// power", "Longest distance") and an entry's place ("2nd best 5 km of 2026"). The server sends codes and numbers
// (the engine's effort code, the year, the ranks, the value with its unit); the words are made here, once.
import type { CheckReason, CheckedRecord } from './api/records'
import type { RecordBadge } from './api/workout'
import { duration, km, metres, pace } from './format/units'

// The engine's standard distances (trailden_engine.records.efforts.DEFAULT_DISTANCES) as a page names them.
const DISTANCE_NAMES: Record<string, string> = {
  '1mile': '1 mile',
  half_marathon: 'half marathon',
  marathon: 'marathon',
}

// The whole-workout efforts: [the word for "best", what it is].
const WHOLE: Record<string, [string, string]> = {
  'longest:distance': ['longest', 'distance'],
  'longest:moving_time': ['longest', 'time'],
  'most:climb': ['most', 'climbing'],
}

const CHANNELS: Record<string, string> = {
  power: 'power',
  grade_adjusted_speed: 'grade-adjusted pace',
  swim_speed: 'pace',
}

/** A distance's name: "5k" -> "5 km", "400m" -> "400 m", "1mile" -> "1 mile". */
export function distanceName(name: string): string {
  if (name in DISTANCE_NAMES) return DISTANCE_NAMES[name]
  const found = /^(\d+)(k|m)$/.exec(name)
  if (found !== null) return `${found[1]} ${found[2] === 'k' ? 'km' : 'm'}`
  return name.replaceAll('_', ' ')
}

/** A duration in seconds as the name of an effort: "5 s", "20 min", "1 h". */
export function durationName(seconds: number): string {
  if (seconds < 60) return `${seconds} s`
  if (seconds < 3600) return `${Math.round(seconds / 60)} min`
  return `${+(seconds / 3600).toFixed(1)} h`
}

/** What an effort is, with the word for its best: ["best", "5 km"], ["longest", "distance"]. */
export function effortWords(effort: string): [string, string] {
  if (effort in WHOLE) return WHOLE[effort]
  const parts = effort.split(':')
  if (parts[0] === 'distance' && parts.length === 2) return ['best', distanceName(parts[1])]
  if (parts[0] === 'duration' && parts.length === 3) {
    return ['best', `${durationName(Number(parts[2]))} ${CHANNELS[parts[1]] ?? parts[1].replaceAll('_', ' ')}`]
  }
  return ['best', effort]
}

/** 1 -> "", 2 -> "2nd ", 3 -> "3rd ", 11 -> "11th ". */
function ordinal(rank: number): string {
  return rank <= 1 ? '' : `${ordinalPlace(rank)} `
}

/** 1 -> "1st", 2 -> "2nd", 11 -> "11th". */
export function ordinalPlace(rank: number): string {
  const tens = rank % 100
  const suffix = tens >= 11 && tens <= 13 ? 'th' : ({ 1: 'st', 2: 'nd', 3: 'rd' } as Record<number, string>)[rank % 10] ?? 'th'
  return `${rank}${suffix}`
}

/** The badge's words: "2nd best 5 km", "Best 20 min power of 2026". Its place at the time, not today's. */
export function badgeText(badge: Pick<RecordBadge, 'effort' | 'year' | 'rank_at_time'>): string {
  return placeText(badge.effort, badge.rank_at_time, badge.year)
}

/** An effort's name as a heading: "5 km", "20 min power", "Longest distance", "Most climbing". */
export function effortName(effort: string): string {
  const [best, what] = effortWords(effort)
  const words = best === 'best' ? what : `${best} ${what}`
  return words.charAt(0).toUpperCase() + words.slice(1)
}

/** An entry's place in its list: "Best 5 km", "2nd best 5 km of 2026", "3rd longest distance". */
export function placeText(effort: string, rank: number, year: number | null): string {
  const [best, what] = effortWords(effort)
  const words = `${ordinal(rank)}${best} ${what}${year === null ? '' : ` of ${year}`}`
  return words.charAt(0).toUpperCase() + words.slice(1)
}

/** An entry's value, with both clocks when it has them. A pool swim's distance record is on swim time (the
 * rests at the wall left out), and the server sends its race clock (the rests in) next to it: "swim time 20:00;
 * race clock 21:00". Every other entry, and a pool swim whose file doesn't say when its lengths were swum, has no
 * race clock: only the value. */
export function clocksValue(entry: Pick<RecordBadge, 'effort' | 'value' | 'unit' | 'race_clock_s'>): string {
  if (entry.unit !== 's' || entry.race_clock_s === null) return badgeValue(entry)
  return `swim time ${duration(entry.value)}; race clock ${duration(entry.race_clock_s)}`
}

/** The badge's value, in its unit: a time, watts, a pace, a distance or climbing. */
export function badgeValue(badge: Pick<RecordBadge, 'effort' | 'value' | 'unit'>): string {
  switch (badge.unit) {
    case 's':
      return duration(badge.value)
    case 'W':
      return `${Math.round(badge.value)} W`
    case 'm/s':
      return badge.effort.split(':')[1] === 'swim_speed' ? pace(badge.value, 100) : pace(badge.value, 1000)
    case 'm':
      return badge.effort === 'most:climb' ? metres(badge.value) : km(badge.value)
  }
}

/** Why a record holder is on the check's list (swim records fix, part 2): the words for the server's codes,
 * fixed (Ákos, 14 Dec). Typed by the contract's enum: a code without words is a compile error. */
export const CHECK_REASONS: Record<CheckReason, string> = {
  watch_distance: 'Pool distance from the watch, not its lengths',
  far_ahead: 'Far ahead of your next best',
}

/** The same, short, after one of its records, when the workout has both reasons: which record has which. */
export const CHECK_REASONS_SHORT: Record<CheckReason, string> = {
  watch_distance: 'the watch\'s distance',
  far_ahead: 'far ahead',
}

/** One all-time place a checked workout holds, with the place and, for the record, the next best when there is
 * one: "100 m, record: 1:02; your next best 1:20" (a pool swim's both clocks, when it has them: "your next best
 * swim time 1:12; race clock 1:15"), "100 m, 2nd: 1:04". */
export function checkedRecordText(record: CheckedRecord): string {
  const next = record.next_value === null ? '' : `; your next best ${clocksValue({
    effort: record.effort, value: record.next_value, unit: record.unit, race_clock_s: record.next_race_clock_s,
  })}`
  const place = record.place === 1 ? 'record' : ordinal(record.place).trim()
  return `${effortName(record.effort)}, ${place}: ${clocksValue(record)}${next}`
}

/** What the check's section says besides its list: `pending` while the records are being worked out (a workout
 * just left out, its next best still to come: never "nothing left to check" then), `nothing` when there is
 * nothing to check, else nothing. */
export function checkNotice(found: { suspects: unknown[]; pending: boolean }): 'pending' | 'nothing' | null {
  if (found.pending) return 'pending'
  return found.suspects.length === 0 ? 'nothing' : null
}
