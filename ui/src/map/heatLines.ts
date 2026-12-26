// The heatmap's lines as one block of numbers (heatmap round 3): what the graphics card draws (heatLayer.ts), and what
// the page itself looks up in: the workout under the pointer, and what is in view (so both ways of drawing, the counted
// one and the plain lines, answer a click alike). Worked out once an answer, never a frame. Pure: tests read it.
//
// A point is three whole numbers: its place on the mercator world, and a mark. Whole numbers because the graphics
// card's own fractions are too coarse for a street (metres at best): the shader takes the map's middle off exactly
// first. East to west the world is 2^32 wide, so a difference taken in 32 bits is always the shorter way round, over the
// date line too; north to south it is 2^31 high.
import type { FeatureCollection, LineString } from 'geojson'
import type { LineProps } from './heatmap'

export const ACROSS = 2 ** 32
export const DOWN = 2 ** 31
type Feature = FeatureCollection<LineString, LineProps>['features'][number]
/** One line of a workout in the block: its points, whose it is (`ids`), and which it is. */
type Part = { from: number; to: number; workout: number; segment: number; detail: boolean }

export type Packed = {
  /** Three numbers a point: across, down, and the mark: the workout's place in `ids` (from bit 2 on), whether it is of a
   * detailed line (bit 1), whether it starts a line (bit 0: nothing is drawn from the point before to it). */
  points: Uint32Array
  count: number // how many points
  ids: number[] // the workouts, oldest first
  parts: Part[]
}

/** A place on the mercator world, each from 0 up to (not including) 1: across from the date line eastwards, down from the
 * north. The same place for a longitude a whole turn away. */
export function mercator(lon: number, lat: number): [number, number] {
  const turns = (lon + 180) / 360
  const down = 0.5 - Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360)) / (2 * Math.PI)
  return [turns - Math.floor(turns), Math.min(1, Math.max(0, down))]
}

/** The light and the detailed lines' features (map/heatmap.ts) as one block, each workout's lines together: the
 * layer counts a workout once at a place because its lines follow each other. `oldestFirst` is the workouts' order in time:
 * the features alone don't have it (zoomed in, a workout all in the detailed box has no light line left, so it would
 * come after newer ones). One that isn't in it goes first: the light answer left it out as the oldest (its cap). Without
 * it: the order given. */
export function packLines(light: Feature[], detail: Feature[], oldestFirst: number[] = []): Packed {
  const order = new Map<number, { feature: Feature; detail: boolean }[]>()
  let count = 0
  for (const [features, detailed] of [[light, false], [detail, true]] as const) {
    for (const feature of features) {
      const id = feature.properties.workout_id
      const lines = order.get(id)
      if (lines === undefined) order.set(id, [{ feature, detail: detailed }])
      else lines.push({ feature, detail: detailed })
      count += feature.geometry.coordinates.length
    }
  }
  const rank = new Map(oldestFirst.map((id, i) => [id, i]))
  const workouts = [...order].sort(([a], [b]) => (rank.get(a) ?? -1) - (rank.get(b) ?? -1))
  const points = new Uint32Array(3 * count)
  const parts: Part[] = []
  let at = 0
  let workout = 0
  for (const [, lines] of workouts) {
    for (const { feature, detail: detailed } of lines) {
      const from = at
      for (const [lon, lat] of feature.geometry.coordinates) {
        const [across, down] = mercator(lon, lat)
        points[3 * at] = Math.round(across * ACROSS) // 2^32 itself becomes 0: the same place
        points[3 * at + 1] = Math.round(down * DOWN)
        points[3 * at + 2] = workout * 4 + (detailed ? 2 : 0) + (at === from ? 1 : 0)
        at += 1
      }
      parts.push({ from, to: at, workout, segment: feature.properties.segment, detail: detailed })
    }
    workout += 1
  }
  return { points, count, ids: workouts.map(([id]) => id), parts }
}

type Place = [number, number]
const wrapped = (value: number) => value - Math.round(value) // the shorter way round

/** The pointer's place, and the places one pixel to its right and one below it (the map may be turned or tilted: near the
 * pointer it is flat enough). */
export type Pointer = { at: Place; right: Place; down: Place }
/** How near a line counts, in pixels: `line` for being under the pointer, the others for passing there (as the layer
 * counts, for a light and for a detailed line). */
export type Near = { line: number; light: number; detail: number }

/** The newest workout with a line under the pointer, and how many workouts pass there, each counted once. Null: no
 * line under the pointer. */
export function underPointer(packed: Packed, pointer: Pointer, near: Near): { id: number; count: number } | null {
  const rx = wrapped(pointer.right[0] - pointer.at[0]) * ACROSS
  const ry = (pointer.right[1] - pointer.at[1]) * DOWN
  const dx = wrapped(pointer.down[0] - pointer.at[0]) * ACROSS
  const dy = (pointer.down[1] - pointer.at[1]) * DOWN
  const area = rx * dy - ry * dx
  if (!(Math.abs(area) > 0)) return null
  const x0 = Math.round(pointer.at[0] * ACROSS)
  const y0 = Math.round(pointer.at[1] * DOWN)
  const { points, count } = packed
  let newest = -1
  let passing = 0
  let last = -1
  let px = 0
  let py = 0
  for (let i = 0; i < count; i += 1) {
    const mark = points[3 * i + 2]
    // From the pointer to the point: in the world's units, then in pixels.
    const across = (points[3 * i] - x0) | 0
    const down = points[3 * i + 1] - y0
    const qx = (across * dy - down * dx) / area
    const qy = (down * rx - across * ry) / area
    if ((mark & 1) === 0) {
      const reach = (mark & 2) === 0 ? near.light : near.detail
      if (Math.min(px, qx) <= reach && Math.max(px, qx) >= -reach && Math.min(py, qy) <= reach && Math.max(py, qy) >= -reach) {
        const ex = qx - px
        const ey = qy - py
        const length = ex * ex + ey * ey
        const along = length === 0 ? 0 : Math.min(1, Math.max(0, -(px * ex + py * ey) / length))
        const off = Math.hypot(px + along * ex, py + along * ey)
        const workout = mark >>> 2
        if (off <= reach && workout !== last) {
          passing += 1
          last = workout
        }
        if (off <= near.line) newest = workout // the order is oldest first
      }
    }
    px = qx
    py = qy
  }
  return newest === -1 ? null : { id: packed.ids[newest], count: passing }
}

/** Whether the piece from `p` to `q` has a part inside the convex `corners` (all from the same middle, in their order round
 * the view). */
function crosses(px: number, py: number, qx: number, qy: number, corners: Place[], turn: number): boolean {
  let from = 0
  let to = 1
  for (let i = 0; i < corners.length; i += 1) {
    const [ax, ay] = corners[i]
    const [bx, by] = corners[(i + 1) % corners.length]
    const inP = turn * ((bx - ax) * (py - ay) - (by - ay) * (px - ax))
    const inQ = turn * ((bx - ax) * (qy - ay) - (by - ay) * (qx - ax))
    if (inP < 0 && inQ < 0) return false
    if (inP < 0) from = Math.max(from, inP / (inP - inQ))
    else if (inQ < 0) to = Math.min(to, inP / (inP - inQ))
    if (from > to) return false
  }
  return true
}

/** What the map says it draws, for the browser check: each workout with a line in view and how many of its lines are
 * (its segments, the light and the detailed ones apart), "12:1,15:2" by id; `detail`, the detailed ones alone. `view`: the
 * places of the map's corners, in their order round it, the longitudes not brought back into one turn (a view may be wider
 * than half the world). Ids and counts only, never a place. */
export function summaryInView(packed: Packed, view: Place[]): { all: string; detail: string } {
  const x0 = view.reduce((sum, [x]) => sum + x, 0) / view.length
  const y0 = view.reduce((sum, [, y]) => sum + y, 0) / view.length
  const corners = view.map(([x, y]): Place => [(x - x0) * ACROSS, (y - y0) * DOWN])
  const [a, b, c] = corners
  const turn = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) < 0 ? -1 : 1
  const cx = Math.round((x0 - Math.floor(x0)) * ACROSS) // the points: the shorter way round from the view's middle
  const cy = Math.round(y0 * DOWN)
  const all = new Map<number, Set<string>>()
  const detailed = new Map<number, Set<string>>()
  const { points } = packed
  for (const part of packed.parts) {
    let seen = false
    for (let i = part.from; i + 1 < part.to && !seen; i += 1) {
      const px = (points[3 * i] - cx) | 0
      const py = points[3 * i + 1] - cy
      seen = crosses(px, py, px + ((points[3 * i + 3] - points[3 * i]) | 0), points[3 * i + 4] - cy, corners, turn)
    }
    if (!seen) continue
    const id = packed.ids[part.workout]
    for (const found of part.detail ? [all, detailed] : [all]) {
      const names = found.get(id) ?? new Set<string>()
      names.add(`${part.detail ? 'detail' : 'light'}:${part.segment}`)
      found.set(id, names)
    }
  }
  const text = (found: Map<number, Set<string>>) =>
    [...found].sort(([p], [q]) => p - q).map(([id, names]) => `${id}:${names.size}`).join(',')
  return { all: text(all), detail: text(detailed) }
}
