// A workout's route as the map draws it (pure: no MapLibre here, so a test reads it): the training segments as
// one layer, the stretches cut out of the training time (a car drive, a lift) as another, drawn dimmed, and the
// start and the finish. The points stay as the server sent them (GeoJSON's order, longitude first); this file
// never prints one.
import type { Feature, FeatureCollection, MultiLineString, Point } from 'geojson'
import type { RouteBox, RouteSegment } from '../api/workout'

export type RouteLayers = {
  training: Feature<MultiLineString>
  cut: Feature<MultiLineString>
  ends: FeatureCollection<Point, { end: 'start' | 'finish' }>
}

function lines(segments: RouteSegment[]): Feature<MultiLineString> {
  return {
    type: 'Feature',
    properties: {},
    geometry: { type: 'MultiLineString', coordinates: segments.map((segment) => segment.coordinates) },
  }
}

function point(end: 'start' | 'finish', at: number[]): Feature<Point, { end: 'start' | 'finish' }> {
  return { type: 'Feature', properties: { end }, geometry: { type: 'Point', coordinates: at } }
}

/** The layers of a route: its training segments, its cut ones, and where it starts and finishes (the first and
 * the last point of all its segments, cut ones included: a car drive home ends there). */
export function routeLayers(segments: RouteSegment[]): RouteLayers {
  // The finish first, so the start is drawn over it where a loop comes back to where it began.
  const ends: Feature<Point, { end: 'start' | 'finish' }>[] = []
  const first = segments[0]?.coordinates[0]
  const last = segments.at(-1)?.coordinates.at(-1)
  if (last !== undefined) ends.push(point('finish', last))
  if (first !== undefined) ends.push(point('start', first))
  return {
    training: lines(segments.filter((segment) => segment.kind === 'route')),
    cut: lines(segments.filter((segment) => segment.kind === 'cut')),
    ends: { type: 'FeatureCollection', features: ends },
  }
}

/** What the map fits to, as MapLibre's bounds ([[west, south], [east, north]]): the route's box, which is the
 * training segments' (the server's, so a heatmap isn't stretched by a drive), widened to hold the cut segments too:
 * a car drive is drawn, so the map shows it. Longitudes run on past 180 at the date line (the server keeps them
 * continuous along the route): MapLibre draws across it. */
export function routeBounds(box: RouteBox, segments: RouteSegment[] = []): [[number, number], [number, number]] {
  let { south, west, north, east } = box
  for (const segment of segments) {
    if (segment.kind !== 'cut') continue
    for (const [lon, lat] of segment.coordinates) {
      south = Math.min(south, lat)
      north = Math.max(north, lat)
      west = Math.min(west, lon)
      east = Math.max(east, lon)
    }
  }
  return [[west, south], [east, north]]
}

/** Where the route was at `second` (seconds after the workout's first, as the chart's x axis counts them): on
 * the segment that holds it, between its two nearest points (a straight line between them, as the map draws it);
 * in a gap between segments (a pause), the nearer end. Null without a point. For the chart's hover: never
 * printed. */
export function pointAt(segments: RouteSegment[], second: number): [number, number] | null {
  let best: [number, number] | null = null
  let gap = Infinity
  for (const segment of segments) {
    const { seconds, coordinates } = segment
    if (seconds.length === 0) continue
    const first = seconds[0]
    const last = seconds[seconds.length - 1]
    if (second >= first && second <= last) {
      // The last point at or before the second, by halving.
      let lo = 0
      let hi = seconds.length - 1
      while (hi - lo > 1) {
        const mid = (lo + hi) >> 1
        if (seconds[mid] <= second) lo = mid
        else hi = mid
      }
      const span = seconds[hi] - seconds[lo]
      const f = span > 0 ? Math.min(1, Math.max(0, (second - seconds[lo]) / span)) : 0
      const [x0, y0] = coordinates[lo]
      const [x1, y1] = coordinates[hi]
      return [x0 + f * (x1 - x0), y0 + f * (y1 - y0)]
    }
    const away = second < first ? first - second : second - last
    if (away < gap) {
      gap = away
      const at = second < first ? coordinates[0] : coordinates[coordinates.length - 1]
      best = [at[0], at[1]]
    }
  }
  return best
}
