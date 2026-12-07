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
