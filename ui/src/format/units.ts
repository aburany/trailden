// The one place numbers and days become text (review S2). The API sends SI units with the unit in the name
// (distance_m, moving_s, avg_speed_mps) and days as the server's "YYYY-MM-DD"; this module formats them.
// A day is never parsed into a local Date: the browser's own zone is not the athlete's day rule (it is wrong
// on a trip). Days are handled as calendar dates in UTC, here and in charts (`dayToUtcMs`).

/** A local day as the server gives it: "YYYY-MM-DD". */
export type Day = string

export const NONE = '–'
const LOCALE = 'en-GB'
const DAY_SHAPE = /^(\d{4})-(\d{2})-(\d{2})$/

function fixed(value: number, digits: number): string {
  return new Intl.NumberFormat(LOCALE, { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(value)
}

function usable(value: number | null | undefined): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

/** Metres as kilometres: "10.00 km". */
export function km(metres: number | null | undefined, digits = 2): string {
  return usable(metres) && metres >= 0 ? `${fixed(metres / 1000, digits)} km` : NONE
}

/** Metres as metres, whole: "1,234 m" (climbing, a short distance). */
export function metres(value: number | null | undefined): string {
  return usable(value) ? `${fixed(Math.round(value), 0)} m` : NONE
}

/** Seconds as h:mm:ss, or m:ss under an hour: "1:02:03", "42:05". */
export function duration(seconds: number | null | undefined): string {
  if (!usable(seconds) || seconds < 0) return NONE
  const whole = Math.round(seconds)
  const h = Math.floor(whole / 3600)
  const m = Math.floor((whole % 3600) / 60)
  const s = whole % 60
  const ss = String(s).padStart(2, '0')
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`
}

/** The distances a pace is given per: a kilometre (running, walking), 100 m (swimming), 500 m (rowing). */
export type PacePer = 1000 | 500 | 100
const PACE_UNIT: Record<PacePer, string> = { 1000: '/km', 500: '/500 m', 100: '/100 m' }

/** A speed in metres per second as a pace: "4:35 /km", "1:52 /100 m". */
export function pace(metresPerSecond: number | null | undefined, per: PacePer = 1000): string {
  if (!usable(metresPerSecond) || metresPerSecond <= 0) return NONE
  return `${duration(per / metresPerSecond)} ${PACE_UNIT[per]}`
}

/** A speed in metres per second as km/h: "28.4 km/h". */
export function speed(metresPerSecond: number | null | undefined, digits = 1): string {
  return usable(metresPerSecond) && metresPerSecond >= 0 ? `${fixed(metresPerSecond * 3.6, digits)} km/h` : NONE
}

/** Load points, whole: "64". */
export function points(value: number | null | undefined): string {
  return usable(value) && value >= 0 ? fixed(Math.round(value), 0) : NONE
}

/** The parts of a day; throws on anything that isn't "YYYY-MM-DD" of a real date. */
export function parseDay(day: Day): { year: number; month: number; day: number } {
  const found = DAY_SHAPE.exec(day)
  if (found === null) throw new Error('not a day (YYYY-MM-DD)')
  const [year, month, date] = [Number(found[1]), Number(found[2]), Number(found[3])]
  const check = new Date(Date.UTC(year, month - 1, date))
  if (check.getUTCFullYear() !== year || check.getUTCMonth() !== month - 1 || check.getUTCDate() !== date) {
    throw new Error('not a day (YYYY-MM-DD)')
  }
  return { year, month, day: date }
}

/** Whether a text is a real date as the server takes it: "2026-12-29". */
export function isDay(text: string | null | undefined): text is Day {
  if (typeof text !== 'string') return false
  try {
    return parseDay(text).year >= 1900
  } catch {
    return false
  }
}

/** Midnight UTC of a day, in milliseconds: the x value of a chart's time axis (treated as UTC there too). */
export function dayToUtcMs(day: Day): number {
  const { year, month, day: date } = parseDay(day)
  return Date.UTC(year, month - 1, date)
}

/** The day `n` days after `day` ("2026-03-01" + 1 = "2026-03-02"). */
export function addDays(day: Day, n: number): Day {
  return new Date(dayToUtcMs(day) + n * 86_400_000).toISOString().slice(0, 10)
}

/** How many days from `first` to `last`, both counted ("2026-03-01" to "2026-03-01" is 1). */
export function daysFromTo(first: Day, last: Day): number {
  return Math.round((dayToUtcMs(last) - dayToUtcMs(first)) / 86_400_000) + 1
}

/** The day nearest to a chart's time axis value (milliseconds, UTC midnights): "2026-03-02". */
export function utcMsToDay(ms: number): Day {
  return new Date(Math.round(ms / 86_400_000) * 86_400_000).toISOString().slice(0, 10)
}

/** A number of fitness, fatigue or load points, one decimal: "62.5", "-3.0". */
export function pointsOne(value: number | null | undefined): string {
  return usable(value) ? fixed(value, 1) : NONE
}

/** A percentage, one decimal: "-28.0 %". */
export function percent(value: number | null | undefined): string {
  return usable(value) ? `${fixed(value, 1)} %` : NONE
}

/** A day for reading: "Mon 2 Mar 2026" (put together from its parts: the punctuation between them differs
 * between ICU versions, so between the browser and Node). */
export function formatDay(day: Day | null | undefined): string {
  if (day == null) return NONE
  const parts = new Intl.DateTimeFormat(LOCALE, {
    timeZone: 'UTC', weekday: 'short', day: 'numeric', month: 'short', year: 'numeric',
  }).formatToParts(dayToUtcMs(day))
  const part = (type: Intl.DateTimeFormatPartTypes) => parts.find((found) => found.type === type)?.value ?? ''
  return `${part('weekday')} ${part('day')} ${part('month')} ${part('year')}`
}

/** The weekday of a server day, in full: "2026-03-05" -> "Thursday". */
export function weekday(day: Day): string {
  return new Intl.DateTimeFormat(LOCALE, { timeZone: 'UTC', weekday: 'long' }).format(dayToUtcMs(day))
}

/** The athlete's clock at a workout's start, from the server's `local_start` ("2026-03-06T23:15:00-05:00"):
 * "23:15". Read from the text, never through a Date in the browser's zone. */
export function wallClock(localStart: string): string {
  const found = /^\d{4}-\d{2}-\d{2}T(\d{2}):(\d{2})/.exec(localStart)
  if (found === null) throw new Error('not a local start')
  return `${found[1]}:${found[2]}`
}

/** The same clock to the second: "23:15:42". */
export function wallClockSeconds(local: string): string {
  const found = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:(\d{2})/.exec(local)
  if (found === null) throw new Error('not a local start')
  return `${wallClock(local)}:${found[1]}`
}

/** The day of the month of a server day, for a calendar's cell: "2026-03-05" -> "5". */
export function dayOfMonth(day: Day): string {
  return String(parseDay(day).day)
}

const MONTH_SHAPE = /^(\d{4})-(0[1-9]|1[0-2])$/

/** Whether a text is a month as the server takes and gives it: "2026-11". */
export function isMonth(text: string | null | undefined): text is string {
  return typeof text === 'string' && MONTH_SHAPE.test(text)
}

/** The twelve months' names, January first, for a choice of one. */
export const MONTHS: string[] = Array.from({ length: 12 }, (_, i) =>
  new Intl.DateTimeFormat(LOCALE, { timeZone: 'UTC', month: 'long' }).format(Date.UTC(2026, i, 1)))

/** A month as the server gives it ("2026-11") for reading: "November 2026". */
export function formatMonth(month: string): string {
  const found = MONTH_SHAPE.exec(month)
  if (found === null) throw new Error('not a month (YYYY-MM)')
  const parts = new Intl.DateTimeFormat(LOCALE, { timeZone: 'UTC', month: 'long', year: 'numeric' })
    .formatToParts(Date.UTC(Number(found[1]), Number(found[2]) - 1, 1))
  const part = (type: Intl.DateTimeFormatPartTypes) => parts.find((p) => p.type === type)?.value ?? ''
  return `${part('month')} ${part('year')}`
}
