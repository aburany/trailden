// The form chart's lines from the server's answer (step 7c), pure, so they are tested without a canvas.
//
// The days before the model's numbers settle are still building up (the first 126 days of the history: the
// averages haven't seen enough days to trust them). They are drawn, faint and dashed, never hidden and never as
// numbers to trust: every line is split on the same day (the model's, not each number's: fatigue alone settles
// after 21 days, but form, made from fitness, needs the 126), and the faint part ends on the first settled day so
// the two meet.
import { addDays, dayToUtcMs, utcMsToDay, type Day } from '../format/units'

/** The day the chart's numbers are settled from: the form's (it needs the longest history); for a sport that has
 * no form on any day (its fitness under the floor) the day after its fitness settles (a form is made from the
 * day before's fitness). Null: none of the days shown is. */
export function modelSettledFrom(settled: { fitness: Day | null; form: Day | null }): Day | null {
  if (settled.form !== null) return settled.form
  return settled.fitness === null ? null : addDays(settled.fitness, 1)
}

/** A point of a time axis: midnight UTC of the day (ms) and the value (null: a gap). */
export type Pair = [number, number | null]

export function pairs(days: Day[], values: (number | null)[]): Pair[] {
  return days.map((day, i) => [dayToUtcMs(day), values[i] ?? null])
}

/** A line split at the day its numbers are settled from (null: not settled on any day of the answer, so all of
 * it is still building up). */
export function splitSettled(days: Day[], values: (number | null)[], settledFrom: Day | null): {
  building: Pair[]
  settled: Pair[]
} {
  const all = pairs(days, values)
  if (settledFrom === null) return { building: all, settled: [] }
  const from = dayToUtcMs(settledFrom)
  const firstSettled = all.findIndex(([x]) => x >= from)
  if (firstSettled === -1) return { building: all, settled: [] }
  return { building: all.slice(0, firstSettled + (firstSettled > 0 ? 1 : 0)), settled: all.slice(firstSettled) }
}

/** The days still building up, as the page says them: from the answer's first day up to (not including) the
 * day the form is settled from; null when none of the answer's days is. */
export function buildingUp(days: Day[], settledFrom: Day | null): { first: Day; until: Day | null } | null {
  if (days.length === 0) return null
  if (settledFrom === null) return { first: days[0], until: null }
  return days[0] < settledFrom ? { first: days[0], until: settledFrom } : null
}

/** The day of the answer nearest to a time axis value, or null when it falls outside the answer's days. */
export function dayAt(days: Day[], ms: number): Day | null {
  if (days.length === 0 || !Number.isFinite(ms)) return null
  const day = utcMsToDay(ms)
  if (day < days[0] || day > days[days.length - 1]) return null
  return days.includes(day) ? day : null
}

/** The day before or after `day` among the answer's days (null at an end). */
export function stepDay(days: Day[], day: Day, by: -1 | 1): Day | null {
  const at = days.indexOf(day)
  if (at === -1) return null
  return days[at + by] ?? null
}

/** A form axis's range: its lowest and highest value and the step between its lines. */
export type FormAxis = { min: number; max: number; step: number; clipped: number }

/** The smallest of 1, 2 and 5 times a power of ten that is at least `rough`. */
export function niceStep(rough: number): number {
  if (!(rough > 0) || !Number.isFinite(rough)) return 1
  const power = 10 ** Math.floor(Math.log10(rough))
  return [1, 2, 5, 10].map((times) => times * power).find((step) => step >= rough - power * 1e-9) ?? 10 * power
}

/** The form axis's range (review of 7c, S3): from the values on or after the day the model's numbers settle
 * (`settledFrom`: the form, the sport's usual level, and the classic number's usual level, 0, when `zero`), with
 * a tenth of their spread to spare on each side, out to the next of a few round lines. A sport's first weeks
 * run to about -600 %: drawn over years they would leave every settled day a thin stripe, so the start-up values
 * beyond the range are cut off at the plot's edge (`clipped`: how many, for the page to say). Null when no value
 * shown is settled yet (everything is still building up): the axis then follows the values shown. */
export function formAxis(days: Day[], form: (number | null)[], usual: (number | null)[] | null, settledFrom: Day | null,
  zero: boolean): FormAxis | null {
  if (settledFrom === null) return null
  const settled: number[] = zero ? [0] : []
  const early: number[] = []
  let any = false
  days.forEach((day, i) => {
    const values = [form[i], usual?.[i] ?? null].filter((value): value is number => value !== null && Number.isFinite(value))
    if (day >= settledFrom) {
      if (form[i] !== null && form[i] !== undefined) any = true
      settled.push(...values)
    } else {
      early.push(...values)
    }
  })
  if (!any) return null
  const low = Math.min(...settled)
  const high = Math.max(...settled)
  const spare = Math.max((high - low) / 10, 1)
  const step = niceStep((high - low + 2 * spare) / 4)
  const min = Math.floor((low - spare) / step) * step
  const max = Math.ceil((high + spare) / step) * step
  return { min, max, step, clipped: early.filter((value) => value < min || value > max).length }
}
