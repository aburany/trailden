// The heatmap's lines as the map draws them (pure: no MapLibre here, so a test reads them): one feature a training
// segment, with its workout's id, its sport and its place among the workout's segments (what the map says it drew:
// ids and counts, never a place). The points stay as the server sent them (GeoJSON's order, longitude first); this
// file never prints one.
import type { FeatureCollection, LineString } from 'geojson'
import type { HeatmapLine } from '../api/heatmap'
import type { Sport } from '../sport'

export type LineProps = { workout_id: number; sport: Sport; segment: number }
type Feature = FeatureCollection<LineString, LineProps>['features'][number]

function feature(line: HeatmapLine, segment: number, coordinates: number[][]): Feature {
  return {
    type: 'Feature',
    properties: { workout_id: line.workout_id, sport: line.sport, segment },
    geometry: { type: 'LineString', coordinates },
  }
}

/** Every training segment of `lines` (of `sport` only, when given) as a feature. */
export function heatmapFeatures(lines: HeatmapLine[], sport: Sport | null = null): FeatureCollection<LineString, LineProps> {
  return {
    type: 'FeatureCollection',
    features: lines.filter((line) => sport === null || line.sport === sport).flatMap((line) =>
      line.segments.map((coordinates, segment) => feature(line, segment, coordinates))),
  }
}

/** What the map fits to, as MapLibre's bounds ([[west, south], [east, north]]): every point of `lines` (of `sport`
 * only, when given). Null without a point: the map shows the world. */
export function linesBounds(lines: HeatmapLine[], sport: Sport | null = null): [[number, number], [number, number]] | null {
  let south = Infinity
  let west = Infinity
  let north = -Infinity
  let east = -Infinity
  for (const line of lines) {
    if (sport !== null && line.sport !== sport) continue
    for (const segment of line.segments) {
      for (const [lon, lat] of segment) {
        south = Math.min(south, lat)
        north = Math.max(north, lat)
        west = Math.min(west, lon)
        east = Math.max(east, lon)
      }
    }
  }
  return Number.isFinite(south) ? [[west, south], [east, north]] : null
}

// How far from the middle of the athlete's lines a line may be and still be in the first view (km, between the
// middles of their boxes): further than a long ride from home, nearer than a trip abroad. Our choice.
export const NEAR_KM = 300
const KM_PER_DEGREE = 111.2
const TURN = 360

type Bounds = [[number, number], [number, number]]
type Placed = { line: HeatmapLine; lon: number; lat: number }

function middle(line: HeatmapLine): [number, number] | null {
  const bounds = linesBounds([line])
  return bounds === null ? null : [(bounds[0][0] + bounds[1][0]) / 2, (bounds[0][1] + bounds[1][1]) / 2]
}

function median(values: number[]): number {
  const sorted = [...values].sort((a, b) => a - b)
  const half = Math.floor(sorted.length / 2)
  return sorted.length % 2 === 1 ? sorted[half] : (sorted[half - 1] + sorted[half]) / 2
}

/** `lon` moved by whole turns into [from, from + 360): exactly itself when it is there already. */
function into(lon: number, from: number): number {
  return lon - Math.floor((lon - from) / TURN) * TURN
}

/** Where the circle of longitudes is cut so that no group of lines is split: in the middle of the widest gap
 * between the lines' middles (the middle: a line's own longitude, a rounding away, would land a turn off). A
 * group across the date line then stays one group (its longitudes run past 180), and the median of the
 * longitudes is a median of where the lines are, not of the map's numbers. */
function cutOf(lons: number[]): number {
  const sorted = lons.map((lon) => into(lon, -180)).sort((a, b) => a - b)
  let widest = sorted[0] + TURN - sorted[sorted.length - 1] // the gap across the date line
  let cut = sorted[sorted.length - 1] + widest / 2
  for (let i = 1; i < sorted.length; i += 1) {
    if (sorted[i] - sorted[i - 1] > widest) {
      widest = sorted[i] - sorted[i - 1]
      cut = sorted[i - 1] + widest / 2
    }
  }
  return cut
}

/** The bounds of `placed`, each line moved by whole turns (`shift` of its middle's longitude), then the box
 * moved by whole turns so its west side is from -180 up to 180: a view across the date line runs past 180 on its
 * east side, as MapLibre fits it. */
function boundsOf(placed: Placed[], shift: (lon: number) => number): Bounds | null {
  let found: Bounds | null = null
  for (const { line, lon: at } of placed) {
    const own = linesBounds([line])
    if (own === null) continue
    const moved = shift(at)
    const west = own[0][0] + moved
    const east = own[1][0] + moved
    found = found === null ? [[west, own[0][1]], [east, own[1][1]]]
      : [[Math.min(found[0][0], west), Math.min(found[0][1], own[0][1])],
        [Math.max(found[1][0], east), Math.max(found[1][1], own[1][1])]]
  }
  if (found === null) return null
  if (found[1][0] - found[0][0] >= TURN) return [[-180, found[0][1]], [180, found[1][1]]]
  const moved = -Math.floor((found[0][0] + 180) / TURN) * TURN
  return moved === 0 ? found : [[found[0][0] + moved, found[0][1]], [found[1][0] + moved, found[1][1]]]
}

/** The first view of `lines` (of `sport` only, when given), and what the page may say of it (review of 7c, C5):
 * - `most`: the lines whose middle is within `NEAR_KM` of the middle of them all (the median of their middles,
 *   the longitudes taken where no group of lines is cut, the date line too) are more than half of them: the
 *   view fits them, and `away` says how many are left outside it (a trip far away doesn't shrink home to a
 *   dot; a zoom out shows them);
 * - otherwise no place holds most of them (two places far apart, as many lines in each): the view fits every
 *   line, `most` is false and `away` 0, and the page doesn't say where most of them are.
 * Null bounds: no line. Never the whole world while there are lines. */
export function firstView(lines: HeatmapLine[], sport: Sport | null = null): {
  bounds: Bounds | null
  away: number
  most: boolean
} {
  const placed: Placed[] = []
  for (const line of lines) {
    if (sport !== null && line.sport !== sport) continue
    const at = middle(line)
    if (at !== null) placed.push({ line, lon: at[0], lat: at[1] })
  }
  if (placed.length === 0) return { bounds: null, away: 0, most: false }
  const cut = cutOf(placed.map((one) => one.lon))
  const lon = into(median(placed.map((one) => into(one.lon, cut))), -180)
  const lat = median(placed.map((one) => one.lat))
  const scale = Math.cos((lat * Math.PI) / 180)
  const near = placed.filter((one) => {
    const across = into(one.lon - lon, -180) // the shorter way round
    return Math.hypot(across * scale, one.lat - lat) * KM_PER_DEGREE <= NEAR_KM
  })
  if (near.length * 2 > placed.length) {
    // Each near line within half a turn of the middle.
    const bounds = boundsOf(near, (at) => Math.round((lon - at) / TURN) * TURN)
    return { bounds, away: placed.length - near.length, most: true }
  }
  // Every line where the cut puts it: the widest gap left out of the view.
  return { bounds: boundsOf(placed, (at) => -Math.floor((at - cut) / TURN) * TURN), away: 0, most: false }
}

/** The sports of `lines`, in the sport module's order. */
export function sportsOf(lines: HeatmapLine[], order: Sport[]): Sport[] {
  const found = new Set(lines.map((line) => line.sport))
  return order.filter((sport) => found.has(sport))
}

/** What the map says it drew, from its rendered features: each workout's id with how many of its segments are
 * drawn ("12:1,15:2"), sorted by id. A segment is a number, or a name (the light and the detailed layers together:
 * "light:0", "detail:0"). Ids and counts only, never a place. */
export function drawnSummary(features: { properties: Record<string, unknown> | null }[]): string {
  const segments = new Map<number, Set<number | string>>()
  for (const feature of features) {
    const id = feature.properties?.workout_id
    const segment = feature.properties?.segment
    if (typeof id !== 'number' || (typeof segment !== 'number' && typeof segment !== 'string')) continue
    const found = segments.get(id) ?? new Set<number | string>()
    found.add(segment)
    segments.set(id, found)
  }
  return [...segments].sort(([a], [b]) => a - b).map(([id, found]) => `${id}:${found.size}`).join(',')
}

// --- heatmap round 2: the detailed lines of a zoomed-in view -----------------------------------------------------

/** From this zoom on (MapLibre's), the page asks for the detailed lines of the view's box. The light lines (25 m)
 * were made for zoom 12, where 25 m is two pixels (engine README, "The route line"); at 13 it is four, and their
 * corners start to show. */
export const DETAIL_ZOOM = 13
/** The most the server takes, each way, in degrees of latitude and of longitude (api/heatmap.py, DETAIL_SPAN_MAX):
 * twice the frame's widest map at DETAIL_ZOOM. */
export const DETAIL_SPAN_MAX = 0.2
// A little under the limit, so a box made from a middle and half of it each way never rounds past it.
const SPAN_ASKED = DETAIL_SPAN_MAX * 0.98

/** A box in degrees, as MapLibre's bounds give it: east may run past 180 across the date line. */
export type Box = { south: number; west: number; north: number; east: number }
/** Where the detailed lines are drawn: the box an answer covers, and the workouts it holds. Only those workouts'
 * light lines are cut there: one the answer lacks (capped, a line not worked out when it was asked, a sport the
 * contract no longer names) keeps its light line. */
export type Cover = { box: Box; ids: Set<number> }

/** `value` modulo 360, from 0 up to (not including) 360. */
function turned(value: number): number {
  return ((value % TURN) + TURN) % TURN
}

/** The box the page asks detailed lines for: the view's box, at most DETAIL_SPAN_MAX each way around its middle (a
 * tilted map sees to the horizon; a very large screen), its west moved by whole turns into -180 to 180. */
export function askedBox(view: Box): Box {
  let { south, west, north, east } = view
  if (north - south > SPAN_ASKED) {
    const middle = (north + south) / 2
    south = Math.max(-90, middle - SPAN_ASKED / 2)
    north = Math.min(90, middle + SPAN_ASKED / 2)
  }
  if (east - west > SPAN_ASKED) {
    const middle = (west + east) / 2
    west = middle - SPAN_ASKED / 2
    east = middle + SPAN_ASKED / 2
  }
  const moved = Math.floor((west + 180) / TURN) * TURN
  return { south, west: west - moved, north, east: east - moved }
}

/** Whether `lon`, `lat` lies in `box` (its longitudes counted round the circle). */
function isIn(box: Box, lon: number, lat: number): boolean {
  return lat >= box.south && lat <= box.north && turned(lon - box.west) <= box.east - box.west
}

/** Whether `box` (an answer's) covers all of `view` (either may be a turn away from the other). */
export function covers(box: Box, view: Box): boolean {
  const width = view.east - view.west
  if (view.south < box.south || view.north > box.north || width >= TURN) return false
  return turned(view.west - box.west) + width <= box.east - box.west
}

/** Which part of the piece from `p` to `q` (longitude, latitude) lies inside `box`: [t0, t1] along it (0 at `p`,
 * 1 at `q`), or null when none of it does, or only a point (a corner touched). Worked out in the box's frame: `p` moved
 * by whole turns to within half a turn of the box's west side, `q` by the same (a piece is under half a turn). */
function insideOf(p: number[], q: number[], box: Box): [number, number] | null {
  const lon = box.west - TURN / 2 + turned(p[0] - box.west + TURN / 2)
  const moved = lon - p[0]
  let t0 = 0
  let t1 = 1
  for (const [from, step, low, high] of [[lon, q[0] + moved - lon, box.west, box.east], [p[1], q[1] - p[1], box.south, box.north]]) {
    if (step === 0) {
      if (from < low || from > high) return null
      continue
    }
    const a = (low - from) / step
    const b = (high - from) / step
    t0 = Math.max(t0, Math.min(a, b))
    t1 = Math.min(t1, Math.max(a, b))
    if (t0 >= t1) return null
  }
  return [t0, t1]
}

/** The point at `t` along the piece from `p` to `q`, in their own numbers (as stored: a drawing only). */
function along(p: number[], q: number[], t: number): number[] {
  return t === 0 ? p : t === 1 ? q : [p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])]
}

/** The parts of a line inside `box` (`keep` "inside") or outside it ("outside"), each piece cut at the box's edge. */
function parts(coordinates: number[][], box: Box, keep: 'inside' | 'outside'): number[][][] {
  const found: number[][][] = []
  let run: number[][] | null = null
  const close = () => {
    if (run !== null) found.push(run)
    run = null
  }
  // From the end of the run open (it ends where `from` is) or a new one, to `to`.
  const reach = (from: number[], to: number[]) => {
    if (run === null) run = [from, to]
    else run.push(to)
  }
  for (let i = 0; i + 1 < coordinates.length; i += 1) {
    const p = coordinates[i]
    const q = coordinates[i + 1]
    const inside = insideOf(p, q, box)
    if (keep === 'outside') {
      if (inside === null) {
        reach(p, q)
        continue
      }
      if (inside[0] > 0) reach(p, along(p, q, inside[0]))
      close()
      if (inside[1] < 1) reach(along(p, q, inside[1]), q)
    } else {
      if (inside === null) {
        close()
        continue
      }
      if (inside[0] > 0) close()
      reach(along(p, q, inside[0]), along(p, q, inside[1]))
      if (inside[1] < 1) close()
    }
  }
  close()
  return found
}

/** The light lines' features with what the detailed lines replace left out (heatmap round 2): each workout the
 * cover holds is cut at its box's edge, and only its parts outside the box are drawn (a workout the cover doesn't hold
 * stays whole). The detailed lines are cut at the same edge (detailFeatures), so the two meet there and nothing is
 * drawn twice or left blank; each part keeps its segment's number. `replaced`: how many of those workouts' light
 * points lie inside the box (a count, for the browser check). Without a cover: every light line, as heatmapFeatures. */
export function lightFeatures(lines: HeatmapLine[], sport: Sport | null = null, cover: Cover | null = null): {
  features: FeatureCollection<LineString, LineProps>
  replaced: number
} {
  if (cover === null) return { features: heatmapFeatures(lines, sport), replaced: 0 }
  const features: Feature[] = []
  let replaced = 0
  for (const line of lines) {
    if (sport !== null && line.sport !== sport) continue
    const cut = cover.ids.has(line.workout_id)
    line.segments.forEach((coordinates, segment) => {
      if (!cut) {
        features.push(feature(line, segment, coordinates))
        return
      }
      replaced += coordinates.filter(([lon, lat]) => isIn(cover.box, lon, lat)).length
      for (const part of parts(coordinates, cover.box, 'outside')) features.push(feature(line, segment, part))
    })
  }
  return { features: { type: 'FeatureCollection', features }, replaced }
}

/** The detailed lines' features: each segment's parts inside `box` (the answer's), cut at its edge. The server sends
 * whole pieces that meet the box, every point a stored one; the map draws what is inside, where the light lines stop. */
export function detailFeatures(lines: HeatmapLine[], sport: Sport | null, box: Box): FeatureCollection<LineString, LineProps> {
  const features: Feature[] = []
  for (const line of lines) {
    if (sport !== null && line.sport !== sport) continue
    line.segments.forEach((coordinates, segment) => {
      for (const part of parts(coordinates, box, 'inside')) features.push(feature(line, segment, part))
    })
  }
  return { type: 'FeatureCollection', features }
}
