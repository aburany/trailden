// The heatmap's lines as the map draws them (pure: no MapLibre here, so a test reads them): one feature a training
// segment, with its workout's id, its sport and its place among the workout's segments (what the map says it drew:
// ids and counts, never a place). The points stay as the server sent them (GeoJSON's order, longitude first); this
// file never prints one.
import type { FeatureCollection, LineString } from 'geojson'
import type { HeatmapLine } from '../api/heatmap'
import type { Sport } from '../sport'

export type LineProps = { workout_id: number; sport: Sport; segment: number }

/** Every training segment of `lines` (of `sport` only, when given) as a feature. */
export function heatmapFeatures(lines: HeatmapLine[], sport: Sport | null = null): FeatureCollection<LineString, LineProps> {
  return {
    type: 'FeatureCollection',
    features: lines.filter((line) => sport === null || line.sport === sport).flatMap((line) =>
      line.segments.map((coordinates, segment) => ({
        type: 'Feature' as const,
        properties: { workout_id: line.workout_id, sport: line.sport, segment },
        geometry: { type: 'LineString' as const, coordinates },
      }))),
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
 * drawn ("12:1,15:2"), sorted by id. Ids and counts only, never a place. */
export function drawnSummary(features: { properties: Record<string, unknown> | null }[]): string {
  const segments = new Map<number, Set<number>>()
  for (const feature of features) {
    const id = feature.properties?.workout_id
    const segment = feature.properties?.segment
    if (typeof id !== 'number' || typeof segment !== 'number') continue
    const found = segments.get(id) ?? new Set<number>()
    found.add(segment)
    segments.set(id, found)
  }
  return [...segments].sort(([a], [b]) => a - b).map(([id, found]) => `${id}:${found.size}`).join(',')
}
