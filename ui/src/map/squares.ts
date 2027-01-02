// The explored squares as the map draws them (pure: no MapLibre here, so a test reads them). A square is a tile of the web
// map at zoom 14: a column counted from the date line east, a row from the north. The engine has the same arithmetic
// (`trailden_engine.display.explored`): an edge belongs to the square east or south of it. This file never prints a
// place.
import type { FeatureCollection, Polygon } from 'geojson'
import type { Explored } from '../api/explored'
import { viewOfPlaces, type FirstView } from './heatmap'

export const GRID_SIDE = 16384 // 2 to the 14th, the zoom

/** The longitude of a column's west edge, and the latitude of a row's north one. */
export function westOf(column: number): number {
  return (column / GRID_SIDE) * 360 - 180
}
export function northOf(row: number): number {
  return (Math.atan(Math.sinh(Math.PI * (1 - (2 * row) / GRID_SIDE))) * 180) / Math.PI
}

/** The square a place is in, its column within one turn of the Earth; null past the grid's north or south end. */
export function squareAt(lon: number, lat: number): { column: number; row: number } | null {
  const column = Math.floor(((lon + 180) / 360) * GRID_SIDE)
  const row = Math.floor(((1 - Math.asinh(Math.tan((lat * Math.PI) / 180)) / Math.PI) / 2) * GRID_SIDE)
  if (!(row >= 0 && row < GRID_SIDE)) return null
  return { column: ((column % GRID_SIDE) + GRID_SIDE) % GRID_SIDE, row }
}

/** One number for a square. */
export function keyOf(column: number, row: number): number {
  return column * GRID_SIDE + row
}

/** Where each square stands in the answer's columns. */
export function indexOf(squares: Explored['squares']): Map<number, number> {
  return new Map(squares.column.map((column, i) => [keyOf(column, squares.row[i]), i]))
}

/** Squares as the map's shapes: no number of theirs beside them. */
export function squareShapes(column: number[], row: number[]): FeatureCollection<Polygon, Record<string, never>> {
  return {
    type: 'FeatureCollection',
    features: column.map((c, i) => {
      const [west, east, north, south] = [westOf(c), westOf(c + 1), northOf(row[i]), northOf(row[i] + 1)]
      return {
        type: 'Feature',
        properties: {},
        geometry: { type: 'Polygon', coordinates: [[[west, south], [east, south], [east, north], [west, north], [west, south]]] },
      }
    }),
  }
}

/** What the map shows first: where most of it is, a square weighing as much as workouts passed it in the days shown.
 * (Unweighted, a week's tour far away would outweigh the squares round home.) `away`: squares, not workouts. */
export function firstSquares({ column, row, in_year }: Explored['squares']): FirstView {
  return viewOfPlaces(column.map((c, i) => ({
    lon: westOf(c + 0.5), lat: northOf(row[i] + 0.5), weight: in_year[i],
    bounds: [[westOf(c), northOf(row[i] + 1)], [westOf(c + 1), northOf(row[i])]],
  })))
}
