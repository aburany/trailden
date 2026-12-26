// Home's small chart of fitness and fatigue, the arithmetic only (tested without a page): plain SVG, because Home is
// the first page loaded and the chart library is a chunk of its own. The box is 0 to 100 on both sides; the SVG
// stretches it, so a place in it is a percentage of the width and the height.
import { niceStep } from './fitnessSeries'

export type Scale = { min: number; max: number; lines: number[] }

/** The scale for some values: from a round number under the lowest to one over the highest, with at most four lines. */
export function scaleOf(values: (number | null)[]): Scale {
  const real = values.filter((value) => value !== null)
  if (real.length === 0) return { min: 0, max: 1, lines: [] }
  const [low, high] = [Math.min(...real), Math.max(...real)]
  const step = niceStep(Math.max(high - low, 10) / 2) // under 10 points, a wobble must not look like a leap
  const min = Math.floor(low / step) * step
  const max = Math.max(Math.ceil(high / step) * step, min + step)
  const lines = Array.from({ length: Math.round((max - min) / step) + 1 }, (_, i) => min + i * step)
  return { min, max, lines }
}

export function xOf(index: number, count: number): number {
  return count <= 1 ? 100 : (index / (count - 1)) * 100
}

export function yOf(value: number, scale: Scale): number {
  return 100 - ((value - scale.min) / (scale.max - scale.min)) * 100
}

/** The path of the values from `first` to `last` (both drawn); a day without a value is a gap. */
export function pathOf(values: (number | null)[], scale: Scale, first = 0, last = values.length - 1): string {
  let path = ''
  let pen = false
  for (let i = first; i <= last; i += 1) {
    const value = values[i] ?? null
    if (value === null) pen = false
    else {
      path += `${pen ? 'L' : 'M'}${xOf(i, values.length).toFixed(2)} ${yOf(value, scale).toFixed(2)}`
      pen = true
    }
  }
  return path
}

/** The day nearest to a place across the chart (0 to 1), as its index. */
export function indexAt(share: number, count: number): number {
  return Math.min(count - 1, Math.max(0, Math.round(share * (count - 1))))
}
