// The words and numbers of the page "Weight", and what the chart draws: pure, so a test reads them. Kilograms with
// one decimal. No goal, no advice, and no word for good or bad: more and less.
import type { Weight, WeightChange } from '../api/weight'
import { addDays, formatDay, type Day } from '../format/units'

export const RANGES = [
  { key: '3m', label: '3 months', days: 92 },
  { key: 'year', label: 'Year', days: 366 },
  { key: 'all', label: 'All', days: null },
] as const
export type RangeKey = (typeof RANGES)[number]['key']

export function rangeKey(text: string | null): RangeKey {
  return RANGES.find((range) => range.key === text)?.key ?? 'year'
}

export function kilograms(value: number): string {
  return `${value.toFixed(1)} kg`
}

/** "1.5 kg less, smoothed": the change between two smoothed weights, so it needn't be the difference of the two weights
 * he sees in the list; the word says so (report B, B13). */
export function changeText(change: WeightChange | null): string {
  if (change === null) return 'No weight around then'
  const size = Math.abs(change.kilograms).toFixed(1)
  return size === '0.0' ? 'The same, smoothed' : `${size} kg ${change.kilograms > 0 ? 'more' : 'less'}, smoothed`
}

/** "since Sun 22 Nov 2026". */
export function sinceText(change: WeightChange | null): string | null {
  return change === null ? null : `since ${formatDay(change.since)}`
}

/** What is typed as a weight: null: nothing yet; undefined: not a number. A comma is a decimal point. */
export function typedKilograms(text: string): number | null | undefined {
  const trimmed = text.trim()
  if (trimmed === '') return null
  return /^\d{1,3}([.,]\d{1,3})?$/.test(trimmed) ? Number(trimmed.replace(',', '.')) : undefined
}

export const REFUSED: Record<string, string> = {
  value_out_of_range: 'A weight from 20 to 400 kg.',
  day_refused: 'A day up to today, from 1970 on.',
  not_found: 'It is no longer there.',
}

/** `from` and `to`: what the chart's axis covers, so that weeks without a weight at the end are seen. */
export type Shown = { days: Day[]; weights: (number | null)[]; smoothed: (number | null)[]; starts: number; from: Day; to: Day }

const LEAST_KG = 4 // the chart's height at least: a change of 200 g mustn't look like a cliff

/** What the kilogram axis covers when the weights are close together; null: the chart's own choice. */
export function kilogramAxis(weights: (number | null)[]): { min: number; max: number } | null {
  const there = weights.filter((weight) => weight !== null)
  if (there.length === 0) return null
  const [low, high] = [Math.min(...there), Math.max(...there)]
  if (high - low >= LEAST_KG) return null
  const middle = (low + high) / 2
  return { min: Math.floor(middle - LEAST_KG / 2), max: Math.ceil(middle + LEAST_KG / 2) }
}

/** The days of a range, with the smoothed line cut where a new one starts: a day without values is put in the gap, so
 * nothing is drawn across it. */
export function shown(data: Weight, range: RangeKey): Shown {
  const length = RANGES.find((found) => found.key === range)?.days ?? null
  const first = length === null ? '' : addDays(data.today, 1 - length)
  const starts = new Set(data.line_starts)
  // All of it: from his first weight, and a week at least.
  const week = addDays(data.today, -6)
  const from = length !== null ? first : data.days.length > 0 && data.days[0] < week ? data.days[0] : week
  const out: Shown = { days: [], weights: [], smoothed: [], starts: 0, from, to: data.today }
  data.days.forEach((day, i) => {
    if (day < first) return
    if (starts.has(day) && out.days.length > 0) {
      out.days.push(addDays(day, -1))
      out.weights.push(null)
      out.smoothed.push(null)
    }
    if (starts.has(day) || out.days.length === 0) out.starts += 1
    out.days.push(day)
    out.weights.push(data.kilograms[i])
    out.smoothed.push(data.smoothed[i])
  })
  return out
}
