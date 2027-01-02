// The explored squares as the map draws them: where a square lies, which one a place is in, what the map shows first. Made-up
// squares; a check is a yes or no, or a distance from a made-up corner, so a failure prints no place.
import { describe, expect, it } from 'vitest'
import { GRID_SIDE, firstSquares, indexOf, keyOf, northOf, squareAt, squareShapes, westOf } from './squares'

const C = 8500
const R = 5800
const answer = (squares: [column: number, row: number, inYear: number][]) => ({
  column: squares.map(([c]) => C + c), row: squares.map(([, r]) => R + r), workouts: squares.map(([, , n]) => n + 1),
  in_year: squares.map(([, , n]) => n), first: squares.map(() => 0), newest: squares.map(() => 0),
})

describe('a square', () => {
  it('lies where the web map\'s grid says', () => {
    expect([westOf(0), westOf(GRID_SIDE / 2), westOf(GRID_SIDE)]).toEqual([-180, 0, 180])
    expect(northOf(GRID_SIDE / 2)).toBe(0)
    expect(northOf(0)).toBeCloseTo(85.0511, 4)
    expect(northOf(GRID_SIDE)).toBeCloseTo(-85.0511, 4)
  })
  it('is found by a place in it, an edge in the one east or south of it, as the engine has it', () => {
    for (const [x, y] of [[0.5, 0.5], [0.001, 0.999], [0.999, 0.001]]) {
      const found = squareAt(westOf(C + x), northOf(R + y))
      expect([found?.column === C, found?.row === R]).toEqual([true, true])
    }
    const middle = GRID_SIDE / 2
    expect(squareAt(0, 0)).toEqual({ column: middle, row: middle })
    expect(squareAt(-0.0001, 0.0001)).toEqual({ column: middle - 1, row: middle - 1 })
  })
  it('is the same one a turn of the Earth further, and none past the grid\'s ends', () => {
    const [lon, lat] = [westOf(C + 0.5), northOf(R + 0.5)]
    const same = [360, -360, 720].every((turn) => squareAt(lon + turn, lat)?.column === C)
    expect(same).toBe(true)
    expect(squareAt(180, 10)?.column).toBe(0)
    expect([squareAt(10, 85.06), squareAt(10, 89.9), squareAt(10, -85.06), squareAt(10, NaN)]).toEqual([null, null, null, null])
  })
})

describe('the squares of an answer', () => {
  it('are found by their number', () => {
    const places = indexOf(answer([[0, 0, 1], [3, 2, 5]]))
    expect([places.get(keyOf(C + 3, R + 2)), places.get(keyOf(C + 2, R + 3))]).toEqual([1, undefined])
  })
  it('are closed shapes of their own four sides, with nothing beside them', () => {
    const shapes = squareShapes([C], [R])
    const [ring] = shapes.features[0].geometry.coordinates
    expect(ring.length).toBe(5)
    const closed = ring[0][0] === ring[4][0] && ring[0][1] === ring[4][1]
    const spans = Math.max(...ring.map(([lon]) => lon)) - Math.min(...ring.map(([lon]) => lon))
    expect(closed).toBe(true)
    expect(spans).toBeCloseTo(360 / GRID_SIDE, 10)
    expect(shapes.features[0].properties).toEqual({})
    expect(squareShapes([], []).features).toEqual([])
  })
  it('are shown where he passes most, not where the most squares are', () => {
    const home: [number, number, number][] = [[0, 0, 60], [1, 0, 30]]
    const tour = Array.from({ length: 50 }, (_, n): [number, number, number] => [1000 + n, 0, 1])
    const found = firstSquares(answer([...home, ...tour]))
    expect([found.most, found.away]).toEqual([true, 50])
    const wide = (found.bounds as [[number, number], [number, number]])
    expect((wide[1][0] - wide[0][0]) / (360 / GRID_SIDE)).toBeCloseTo(2, 6)
    expect(firstSquares(answer([]))).toEqual({ bounds: null, away: 0, most: false })
  })
})
