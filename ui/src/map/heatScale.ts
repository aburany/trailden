// The heatmap's colours (heatmap round 3): a place's colour says how many workouts pass there. Orange once or twice,
// red regularly, nearly black on the usual streets. The scale is a logarithm (from 1 to 2 workouts is as big a step as
// from 10 to 20), so one pass stays clear on the map and ten still look different from a hundred.
//
// **The scale's dark end** (`topOf`): a fifth of the workouts drawn, as the nearest round number of TOPS. So one
// year of 90 workouts is darkest from 20 on, and all years of 900 from 200 on. It depends on the year and the sport chosen
// only, never on where the map is: panning and zooming don't change what a colour means. (What passes a place does change
// with the zoom: further out, a pixel holds more streets.)
//
// Pure: the layer (heatLayer.ts) gives COLOURS to the graphics card, the legend draws them in the page, tests read them.

/** The scale's dark ends. At most 200: the graphics card counts in 8 bits, so up to 255 (heatLayer.ts). */
const TOPS = [5, 10, 20, 50, 100, 200]
/** The workouts of one answer for one at the dark end. */
const SHARE_OF_ALL = 5

export type Rgba = readonly [number, number, number, number]
/** Where on the scale (0: one workout, 1: the dark end) which colour is, with its opacity; mixed between. */
export const COLOURS: readonly { at: number; rgba: Rgba }[] = [
  { at: 0, rgba: [249, 128, 40, 0.78] },
  { at: 0.3, rgba: [236, 62, 58, 0.86] },
  { at: 0.65, rgba: [159, 18, 57, 0.94] },
  { at: 1, rgba: [59, 7, 40, 0.98] },
]

/** From how many workouts on a place is darkest, when `workouts` are drawn. */
export function topOf(workouts: number): number {
  const aim = Math.max(1, workouts / SHARE_OF_ALL)
  const off = (top: number) => Math.abs(Math.log(top / aim))
  return TOPS.reduce((best, top) => (off(top) < off(best) ? top : best))
}

/** Where `count` workouts lie on the scale that is darkest from `top` on: 0 to 1. */
export function shareOf(count: number, top: number): number {
  return Math.min(1, Math.log(Math.max(1, count)) / Math.log(top))
}

/** The colour of a place `count` workouts pass (0 to 255, and the opacity). The layer's shader mixes the same way. */
export function colourOf(count: number, top: number): Rgba {
  const share = shareOf(count, top)
  const next = Math.max(1, COLOURS.findIndex((stop) => stop.at >= share))
  const [a, b] = [COLOURS[next - 1], COLOURS[next]]
  const part = (share - a.at) / (b.at - a.at)
  return a.rgba.map((from, i) => from + (b.rgba[i] - from) * part) as unknown as Rgba
}

export type Tick = { count: number; at: number; label: string }

/** What the legend names: one workout, the dark end ("20+") and one or two counts between, each where the scale has it. */
export function legendOf(top: number): Tick[] {
  const between = top >= 50 ? [5, 20] : top === 20 ? [5] : top === 10 ? [3] : [2]
  return [1, ...between, top].map((count) => ({ count, at: shareOf(count, top), label: count === top ? `${top}+` : String(count) }))
}

/** The scale as a CSS background, from one workout to the dark end. */
export function legendGradient(): string {
  return `linear-gradient(to right, ${COLOURS.map(({ at, rgba }) => `rgba(${rgba.join(', ')}) ${at * 100}%`).join(', ')})`
}
