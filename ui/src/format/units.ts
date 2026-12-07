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

/** A speed in metres per second as a pace: "4:35 /km". */
export function pace(metresPerSecond: number | null | undefined): string {
  if (!usable(metresPerSecond) || metresPerSecond <= 0) return NONE
  return `${duration(1000 / metresPerSecond)} /km`
}

/** A speed in metres per second as km/h: "28.4 km/h". */
export function speed(metresPerSecond: number | null | undefined, digits = 1): string {
  return usable(metresPerSecond) && metresPerSecond >= 0 ? `${fixed(metresPerSecond * 3.6, digits)} km/h` : NONE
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

/** Midnight UTC of a day, in milliseconds: the x value of a chart's time axis (treated as UTC there too). */
export function dayToUtcMs(day: Day): number {
  const { year, month, day: date } = parseDay(day)
  return Date.UTC(year, month - 1, date)
}

/** The day `n` days after `day` ("2026-03-01" + 1 = "2026-03-02"). */
export function addDays(day: Day, n: number): Day {
  return new Date(dayToUtcMs(day) + n * 86_400_000).toISOString().slice(0, 10)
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

/** The athlete's clock at a workout's start, from the server's `local_start` ("2026-03-06T23:15:00-05:00"):
 * "23:15". Read from the text, never through a Date in the browser's zone. */
export function wallClock(localStart: string): string {
  const found = /^\d{4}-\d{2}-\d{2}T(\d{2}):(\d{2})/.exec(localStart)
  if (found === null) throw new Error('not a local start')
  return `${found[1]}:${found[2]}`
}
