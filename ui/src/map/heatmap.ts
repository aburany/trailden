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

function middle(line: HeatmapLine): [number, number] | null {
  const bounds = linesBounds([line])
  return bounds === null ? null : [(bounds[0][0] + bounds[1][0]) / 2, (bounds[0][1] + bounds[1][1]) / 2]
}

function median(values: number[]): number {
  const sorted = [...values].sort((a, b) => a - b)
  const half = Math.floor(sorted.length / 2)
  return sorted.length % 2 === 1 ? sorted[half] : (sorted[half - 1] + sorted[half]) / 2
}

/** The first view of `lines` (of `sport` only, when given): the lines whose middle is within `NEAR_KM` of the
 * middle of them all (the median of their middles: where most workouts are, so a trip far away doesn't shrink
 * home to a dot), and how many lines are left outside it (`away`: a zoom out shows them). Null bounds: no line. */
export function firstView(lines: HeatmapLine[], sport: Sport | null = null): {
  bounds: [[number, number], [number, number]] | null
  away: number
} {
  const placed = lines.filter((line) => sport === null || line.sport === sport)
    .map((line) => ({ line, at: middle(line) }))
    .filter((found): found is { line: HeatmapLine; at: [number, number] } => found.at !== null)
  if (placed.length === 0) return { bounds: null, away: 0 }
  const lon = median(placed.map(({ at }) => at[0]))
  const lat = median(placed.map(({ at }) => at[1]))
  const scale = Math.cos((lat * Math.PI) / 180)
  const near = placed.filter(({ at }) =>
    Math.hypot((at[0] - lon) * scale, at[1] - lat) * KM_PER_DEGREE <= NEAR_KM).map(({ line }) => line)
  return { bounds: linesBounds(near), away: placed.length - near.length }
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
