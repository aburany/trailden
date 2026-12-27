// The page "Progress": its words and numbers, pure (tested without a page). The answers' sentences come from the server
// (most of them the engine's); what is worked out here is only how a number is written, and where the chart's axis ends.
import type { ProgressAnswer, ProgressComparison, ProgressLine, ProgressSport } from '../api/progress'
import { duration, formatDay } from '../format/units'
import { plural } from './homeText'

/** Whole per cents; the number and its sign stay on one line. */
const per = (whole: number) => `${Math.abs(whole)}\u00a0%`

/** A change in whole per cents with its sign: "+10 %", "−3 %", "0 %". */
export function signed(percent: number): string {
  const whole = Math.round(percent)
  return `${whole > 0 ? '+' : whole < 0 ? '−' : ''}${per(whole)}`
}

/** The range that holds the truth, or null when there is none. */
export function rangeText({ low, high }: { low: number | null; high: number | null }): string | null {
  return low === null || high === null ? null : `${signed(low)} to ${signed(high)}`
}

/** A comparison's change in words, so no sign can seem to contradict the chart's (there 0 % is now): "10 % faster than then
 * (likely 6 % to 15 %)". Without a word for it only the range: "Likely between 3 % worse and 6 % better than then". */
export function changeText({ change, low, high, has_word: word }: ProgressComparison, pace: boolean): string | null {
  if (change === null || low === null || high === null) return null
  const [now, from, to] = [change, low, high].map(Math.round)
  const side = (whole: number) => (whole < 0 ? (pace ? 'slower' : 'worse') : pace ? 'faster' : 'better')
  // The smaller one first, on either side of 0.
  const [near, far] = to <= 0 ? [to, from] : [from, to]
  const across = from < 0 && to > 0
  const range = across ? `${per(from)} ${side(from)} to ${per(to)} ${side(to)}` : `${per(near)} to ${per(far)}`
  if (word) return `${now === 0 ? 'The same as' : `${per(now)} ${side(now)} than`} then (likely ${range})`
  return `Likely between ${range.replace(' to ', ' and ')}${across ? '' : ` ${side(far)}`} than then`
}

/** What a pace now was when the level stood `change` per cent away from now's (so −10 % is a slower time). */
export function paceAt(paceNow: number, change: number): string {
  return duration(paceNow / (1 + change / 100))
}

/** "1:50 per 100 m now, about 2:02 then": a comparison's change as a plain number. Null: not a pace, or it can't be told. */
export function paceThenText(paceNow: number | null, comparison: ProgressComparison): string | null {
  if (paceNow === null || comparison.change === null || !comparison.has_word) return null
  return `${duration(paceNow)} per 100 m now, about ${duration(paceNow * (1 + comparison.change / 100))} then`
}

/** What the page says above everything while there is no full answer; null: nothing to say. */
export function stateText({ files, files_left: left, state, failing }: Pick<ProgressAnswer, 'files' | 'files_left' | 'state' | 'failing'>): string | null {
  if (files === 'reading') return `Your files are read once more for this page. ${plural(left, 'file')} to go, then the answers come.`
  if (files === 'unread' && failing) return `${plural(left, 'file')} could not be read for this page for more than a day. The app tries again every hour.`
  if (files === 'unread') return `${plural(left, 'file')} ${left === 1 ? 'is' : 'are'} still to be read for this page. The app goes on within the hour.`
  if (failing) {
    return state === 'waiting'
      ? 'The answers could not be worked out for more than a day. The app tries again every hour.'
      : 'New answers could not be worked out for more than a day. These are the older ones. The app tries again every hour.'
  }
  if (state === 'waiting') return 'The answers are being worked out. They come within the hour.'
  if (state === 'updating') return 'Something changed. New answers are being worked out and come within the hour.'
  if (state === 'new_week') return 'New week: the answers are being worked out. They come within the hour.'
  return null
}

/** What the chart's line is, and how to read its 0. */
export function chartText({ measured, pace, told_for: day }: Pick<ProgressSport, 'measured' | 'pace' | 'told_for'>): string {
  return `${measured} ${signed(0)} is you on ${formatDay(day)}. Up is ${pace ? 'faster' : 'better'}.`
}

const STEPS = [1, 2, 5, 10, 20, 50, 100]
const LINES = 5

// At most this many times the line's own height is shown beyond the line, on each side.
const WIDER = 1.5

/** The chart's axis: round per cents that hold the whole line and 0. A range so wide that it would press the line flat
 * is cut off at the plot's edge (`WIDER`). */
export function axis({ changes, lows, highs }: Pick<ProgressLine, 'changes' | 'lows' | 'highs'>): { min: number; max: number; interval: number; cut: boolean } {
  const known = (values: (number | null)[]) => values.filter((value) => value !== null)
  const least = Math.min(0, ...known(changes))
  const most = Math.max(0, ...known(changes))
  const room = Math.max(5, (most - least) * WIDER)
  const [low, high] = [Math.min(0, ...known(lows)), Math.max(0, ...known(highs))]
  const from = Math.max(low, least - room)
  const to = Math.min(high, most + room)
  const interval = STEPS.find((step) => (to - from) / step <= LINES) ?? 100
  const min = Math.floor(from / interval) * interval
  const max = Math.ceil(to / interval) * interval || interval
  return { min, max, interval, cut: low < min || high > max }
}

/** The indexes of points that stand alone between two gaps: a line can't show them, so they get a dot. */
export function alone(changes: (number | null)[]): Set<number> {
  const none = (i: number) => (changes[i] ?? null) === null
  return new Set(changes.map((_, i) => i).filter((i) => !none(i) && none(i - 1) && none(i + 1)))
}
