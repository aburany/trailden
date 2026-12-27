// A workout's streams as its charts draw them (pure: no ECharts here, so a test reads it). The server sends
// equal buckets of the cleaned streams (the mean, the lowest and the highest value of each; `chart_of`); this
// file turns them into the channels a page shows, puts a zoomed window's finer buckets into the whole workout's,
// and maps a place on the x axis back to a second of the workout (for the map's marker).
//
// - **Speed or pace by sport** (sport.ts): pace is the distance per (1 km, 500 m, 100 m) over the bucket's mean
//   speed, never a mean of paces; its band is that over the highest and the lowest speed. A speed too slow to read
//   as a pace (a standstill in the bucket) is a gap, not an hour per kilometre.
// - **A channel with no real values is hidden**: every mean missing or 0 (a strength session's file writes a
//   speed of 0).
import type { ChartData, ChartSeries } from '../api/workout'
import { duration, km } from '../format/units'
import { SPORTS, cadenceOf, type Sport } from '../sport'

export type ChannelKey = 'speed' | 'heart_rate' | 'power' | 'altitude' | 'cadence'
export type XAxisKind = 'time' | 'distance'
type Values = (number | null)[]

export type Channel = {
  key: ChannelKey
  name: string // the chart's title: "Pace", "Speed", "Heart rate" ...
  unit: string // after a value: "/km", "km/h", "bpm" ...
  inverse: boolean // pace: lower is faster, drawn upward
  mean: Values
  low: Values
  high: Values
  axisMax: number | null // a cap for the y axis (pace: so one slow bucket doesn't flatten the rest)
  text: (value: number) => string // a value for reading, with its unit
  label: (value: number) => string // the same on an axis, without the unit
}

const ORDER: ChannelKey[] = ['speed', 'heart_rate', 'power', 'altitude', 'cadence']
// The slowest speed drawn as a pace, per distance unit: slower is a gap (about 40 min/km, 20 min/500 m, 8 min/100 m).
const SLOWEST_PACE_S: Record<number, number> = { 1000: 2400, 500: 1200, 100: 480 }

function rounded(value: number, digits: number): number {
  const scale = 10 ** digits
  return Math.round(value * scale) / scale
}

/** Whether a series has a real value: a mean that is a number other than 0. */
export function hasValues(series: ChartSeries | null | undefined): series is ChartSeries {
  return series != null && series.mean.some((value) => value !== null && value !== 0)
}

/** A speed (m/s) as a pace in seconds per `per` metres; null when too slow to read as one. */
export function paceOf(speed: number | null, per: number): number | null {
  if (speed === null || speed <= 0) return null
  const pace = per / speed
  return pace <= SLOWEST_PACE_S[per] ? pace : null
}

function median(values: Values): number | null {
  const found = values.filter((value): value is number => value !== null).sort((a, b) => a - b)
  return found.length === 0 ? null : found[Math.floor(found.length / 2)]
}

function plain(key: ChannelKey, name: string, unit: string, series: ChartSeries, digits = 0): Channel {
  return {
    key, name, unit, inverse: false, mean: series.mean, low: series.low, high: series.high, axisMax: null,
    text: (value) => `${rounded(value, digits)} ${unit}`, label: (value) => String(rounded(value, digits)),
  }
}

/** The channels to draw, in order, for a workout of `sport`: only those with real values. `avgCadence`: the
 * workout's average cadence as recorded, which decides whether a cadence on foot is doubled into steps
 * (`cadenceOf`: the page's own average asks the same). */
export function channelsOf(chart: ChartData, sport: Sport, avgCadence: number | null): Channel[] {
  const out: Channel[] = []
  for (const key of ORDER) {
    const series = chart.channels[key]
    if (!hasValues(series)) continue
    if (key === 'speed') {
      const { rate } = SPORTS[sport]
      if (rate.kind === 'none') continue
      if (rate.kind === 'speed') {
        const kmh = (values: Values) => values.map((value) => (value === null ? null : value * 3.6))
        out.push({
          key, name: 'Speed', unit: 'km/h', inverse: false, mean: kmh(series.mean), low: kmh(series.low),
          high: kmh(series.high), axisMax: null, text: (value) => `${rounded(value, 1)} km/h`,
          label: (value) => String(rounded(value, 1)),
        })
        continue
      }
      const per = rate.per
      const mean = series.mean.map((value) => paceOf(value, per))
      const middle = median(mean)
      const unit = per === 1000 ? '/km' : `/${per} m`
      out.push({
        key, name: 'Pace', unit, inverse: true, mean,
        low: series.high.map((value) => paceOf(value, per)), // the fastest speed is the lowest pace
        high: series.low.map((value) => paceOf(value, per)),
        axisMax: middle === null ? null : Math.ceil(middle * 1.6),
        text: (value) => `${duration(value)} ${unit}`, label: (value) => duration(value),
      })
    } else if (key === 'heart_rate') out.push(plain(key, 'Heart rate', 'bpm', series))
    else if (key === 'power') out.push(plain(key, 'Power', 'W', series))
    else if (key === 'altitude') out.push(plain(key, 'Altitude', 'm', series))
    else {
      const { unit, times } = cadenceOf(sport, avgCadence)
      const steps = (values: Values) => values.map((value) => (value === null ? null : value * times))
      out.push(plain(key, 'Cadence', unit, { mean: steps(series.mean), low: steps(series.low), high: steps(series.high) }))
    }
  }
  return out
}

/** A zoomed window's finer buckets put into the whole workout's: the whole one's buckets before the window and
 * after it, the window's in between. `part` null: the whole workout as it is. */
export function merged(whole: ChartData, part: ChartData | null): ChartData {
  if (part === null) return whole
  const before = whole.elapsed_s.map((t, i) => (t < part.first_s ? i : -1)).filter((i) => i >= 0)
  const after = whole.elapsed_s.map((t, i) => (t >= part.last_s ? i : -1)).filter((i) => i >= 0)
  const pick = <T,>(from: T[], indexes: number[]) => indexes.map((i) => from[i])
  const join = <T,>(wholeValues: T[] | null, partValues: T[] | null, empty: T): T[] => [
    ...pick(wholeValues ?? whole.elapsed_s.map(() => empty), before),
    ...(partValues ?? part.elapsed_s.map(() => empty)),
    ...pick(wholeValues ?? whole.elapsed_s.map(() => empty), after),
  ]
  const channels: ChartData['channels'] = {}
  for (const key of ORDER) {
    const a = whole.channels[key] ?? null
    const b = part.channels[key] ?? null
    if (a === null && b === null) continue
    channels[key] = {
      mean: join(a?.mean ?? null, b?.mean ?? null, null),
      low: join(a?.low ?? null, b?.low ?? null, null),
      high: join(a?.high ?? null, b?.high ?? null, null),
    }
  }
  return {
    ...whole,
    bucket_s: part.bucket_s,
    elapsed_s: join(whole.elapsed_s, part.elapsed_s, 0),
    distance_m: whole.distance_m === null || part.distance_m === null ? null
      : join(whole.distance_m, part.distance_m, null),
    channels,
  }
}

/** Whether the charts can run over the distance: only when the workout has one that grows (an indoor ride can have
 * a distance of 0 m throughout: every line would fall on the left edge). */
export function hasDistanceAxis(chart: ChartData | null): boolean {
  return chart !== null && chart.distance_m !== null && (chart.distance_total_m ?? 0) > 0
}

/** The x value of each bucket on the chosen axis: its second, or the cleaned distance by then (null when the
 * bucket has none). */
export function xValues(chart: ChartData, axis: XAxisKind): (number | null)[] {
  return axis === 'time' || chart.distance_m === null ? chart.elapsed_s : chart.distance_m
}

/** Where the x axis ends: the workout's length, or its cleaned distance. */
export function xMax(chart: ChartData, axis: XAxisKind): number {
  return axis === 'distance' && chart.distance_total_m !== null ? chart.distance_total_m : chart.seconds
}

/** An x value for reading: a time on the clock of the workout, or a distance. */
export function xText(value: number, axis: XAxisKind): string {
  return axis === 'time' ? duration(value) : km(value, value < 10_000 ? 2 : 1)
}

// The steps an axis may have: in seconds of a time axis (never "33:20", "1:06:40"), and in metres of a distance.
const TIME_STEPS = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10_800, 21_600, 43_200, 86_400]
const DISTANCE_STEPS = [10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10_000, 20_000, 50_000, 100_000, 200_000]
const LABEL_PX = 72 // a label and the air around it

/** The step of the x axis when `span` of it is shown on `width` pixels: the smallest whose labels don't touch. */
export function xStep(span: number, width: number, axis: XAxisKind): number {
  const steps = axis === 'time' ? TIME_STEPS : DISTANCE_STEPS
  const most = Math.max(2, Math.floor(width / LABEL_PX))
  return steps.find((step) => span / step <= most) ?? steps[steps.length - 1]
}

/** Whether an axis value is one of its steps: the chart library also marks the two ends of the axis. */
export function onStep(value: number, step: number): boolean {
  return Math.abs(value / step - Math.round(value / step)) < 1e-6
}

function nearest(values: (number | null)[], x: number): number {
  let best = -1
  let gap = Infinity
  values.forEach((value, i) => {
    if (value !== null && Math.abs(value - x) < gap) {
      gap = Math.abs(value - x)
      best = i
    }
  })
  return best
}

/** The second of the workout at `x` on the axis (for the map's marker); null without a bucket. */
export function secondAt(chart: ChartData, axis: XAxisKind, x: number): number | null {
  if (axis === 'time') return Math.max(0, Math.min(chart.seconds - 1, Math.round(x)))
  const i = nearest(xValues(chart, axis), x)
  return i < 0 ? null : Math.round(chart.elapsed_s[i])
}

const SMALLEST_WINDOW_S = 20
const WHOLE_SHARE = 0.98

/** The window (seconds of the grid, `first` up to `last`) a zoom from `from` to `to` on the axis shows; null when
 * it is nearly the whole workout (then the whole one is enough). */
export function windowOf(chart: ChartData, axis: XAxisKind, from: number, to: number): { first: number; last: number } | null {
  let first: number
  let last: number
  if (axis === 'time') {
    first = Math.floor(Math.max(0, from))
    last = Math.ceil(Math.min(chart.seconds, to))
  } else {
    const xs = xValues(chart, axis)
    const inside = xs.map((x, i) => (x !== null && x >= from && x <= to ? i : -1)).filter((i) => i >= 0)
    if (inside.length === 0) return null
    const a = inside[0]
    const b = inside[inside.length - 1]
    first = Math.floor(a > 0 ? chart.elapsed_s[a - 1] : 0)
    last = Math.ceil(b < xs.length - 1 ? chart.elapsed_s[b + 1] : chart.seconds)
  }
  if (last - first < SMALLEST_WINDOW_S) {
    const middle = (first + last) / 2
    first = Math.max(0, Math.floor(middle - SMALLEST_WINDOW_S / 2))
    last = Math.min(chart.seconds, first + SMALLEST_WINDOW_S)
  }
  if (last - first >= WHOLE_SHARE * chart.seconds) return null
  return { first, last }
}
