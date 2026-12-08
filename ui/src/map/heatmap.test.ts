// The heatmap's lines as the map draws them (step 7c, phase C): one feature a training segment, with ids only; the
// bounds of what is drawn; what the map says it drew (ids and counts, never a place). Made-up points at sea.
import { describe, expect, it } from 'vitest'
import type { HeatmapLine } from '../api/heatmap'
import { NEAR_KM, drawnSummary, firstView, heatmapFeatures, linesBounds, sportsOf } from './heatmap'

const lines: HeatmapLine[] = [
  { workout_id: 7, sport: 'run', segments: [[[-30, 10], [-29.5, 10.4]], [[-29.4, 10.5], [-29.2, 10.6]]] },
  { workout_id: 9, sport: 'ride', segments: [[[100, -60], [100.6, -59.5]]] },
]

describe('the heatmap\'s lines', () => {
  it('are one feature a segment, with the workout\'s id, its sport and the segment\'s place', () => {
    const all = heatmapFeatures(lines)
    expect(all.features.map((f) => f.properties)).toEqual([
      { workout_id: 7, sport: 'run', segment: 0 }, { workout_id: 7, sport: 'run', segment: 1 },
      { workout_id: 9, sport: 'ride', segment: 0 },
    ])
    expect(all.features[2].geometry.coordinates).toEqual(lines[1].segments[0])
    expect(heatmapFeatures(lines, 'ride').features.map((f) => f.properties.workout_id)).toEqual([9])
    expect(heatmapFeatures(lines, 'swim').features).toEqual([])
  })
  it('fit what is drawn, or nothing', () => {
    expect(linesBounds(lines)).toEqual([[-30, -60], [100.6, 10.6]])
    expect(linesBounds(lines, 'run')).toEqual([[-30, 10], [-29.2, 10.6]])
    expect(linesBounds(lines, 'swim')).toBeNull()
    expect(linesBounds([])).toBeNull()
  })
  it('name their sports in the sport module\'s order', () => {
    expect(sportsOf(lines, ['ride', 'run', 'swim'])).toEqual(['ride', 'run'])
  })
  it('are said drawn as ids and counts of distinct segments (a feature cut by tiles counts once)', () => {
    expect(drawnSummary([
      { properties: { workout_id: 9, segment: 0 } }, { properties: { workout_id: 7, segment: 1 } },
      { properties: { workout_id: 7, segment: 0 } }, { properties: { workout_id: 7, segment: 1 } },
      { properties: null }, { properties: { workout_id: '7', segment: 0 } },
    ])).toBe('7:2,9:1')
    expect(drawnSummary([])).toBe('')
  })
})

describe('the first view', () => {
  // Made-up places at sea: a home with three workouts, one a long way out, and a trip across the ocean.
  const at = (id: number, sport: 'run' | 'ride', lon: number, lat: number): HeatmapLine =>
    ({ workout_id: id, sport, segments: [[[lon, lat], [lon + 0.02, lat + 0.01]]] })
  const year = [at(1, 'run', -30, 10), at(2, 'run', -29.9, 10.1), at(3, 'ride', -29, 10.5), at(4, 'run', 40, -20)]
  // Whether `bounds` holds every point of `lines` (the bounds may run past 180: a point counts a turn east too).
  // Yes or no only: a failure prints no place.
  const holds = (bounds: [[number, number], [number, number]] | null, lines: HeatmapLine[]): boolean =>
    bounds !== null && lines.every((line) => line.segments.every((segment) => segment.every(([lon, lat]) =>
      lat >= bounds[0][1] && lat <= bounds[1][1]
      && [lon - 360, lon, lon + 360].some((x) => x >= bounds[0][0] && x <= bounds[1][0]))))

  it('fits where most lines are, and counts the ones far from there', () => {
    expect(firstView(year)).toEqual({ bounds: [[-30, 10], [-28.98, 10.51]], away: 1, most: true })
    expect(firstView(year, 'ride')).toEqual({ bounds: [[-29, 10.5], [-28.98, 10.51]], away: 0, most: true })
    expect(firstView([])).toEqual({ bounds: null, away: 0, most: false })
  })
  // Review of 7c, C5: an even split between two places far apart put the median between them, near no line: the
  // view was the world while the page said "starts where most of them are".
  it('fits every line, and says no place holds most, when the lines are split between places far apart', () => {
    const split = [at(1, 'run', -30, 10), at(2, 'run', -29.9, 10.1), at(3, 'run', -20, 15), at(4, 'run', -19.9, 15.1)]
    const found = firstView(split)
    expect(found.most).toBe(false)
    expect(found.away).toBe(0)
    expect(holds(found.bounds, split)).toBe(true)
    // A third more at one of them is most of them: the view is there, the other place away.
    const more = [...split, at(5, 'run', -29.95, 10.05)]
    const most = firstView(more)
    expect([most.most, most.away]).toEqual([true, 2])
    expect(holds(most.bounds, [more[0], more[1], more[4]])).toBe(true)
    expect(holds(most.bounds, [more[2]])).toBe(false)
  })
  it('keeps a place across the date line together, and runs its view past 180', () => {
    // Lines either side of the date line, a few kilometres apart, and one far away: most are at the date line.
    const lines = [at(1, 'run', 179.95, -25), at(2, 'run', 179.97, -25.02), at(3, 'run', -179.98, -25.01),
      at(4, 'ride', -179.96, -25.03), at(5, 'run', -150, 20)]
    const found = firstView(lines)
    expect([found.most, found.away]).toEqual([true, 1])
    const bounds = found.bounds
    expect(bounds !== null && bounds[0][0] < 180 && bounds[1][0] > 180).toBe(true) // across, not round the world
    expect(bounds !== null && bounds[1][0] - bounds[0][0] < 1).toBe(true)
    expect(holds(bounds, lines.slice(0, 4))).toBe(true)
    expect(holds(bounds, [lines[4]])).toBe(false)
    // Only the two on its far side: still one place, the view the short way across.
    const pair = firstView([lines[0], lines[2]])
    expect(pair.most).toBe(true)
    expect(pair.bounds !== null && pair.bounds[1][0] - pair.bounds[0][0] < 1).toBe(true)
  })
  it('keeps a line within NEAR_KM of the middle, and leaves one beyond it out', () => {
    const degrees = NEAR_KM / 111.2 // along a meridian at the equator
    const near = [at(1, 'run', 0, 0), at(2, 'run', 0, 0.001), at(3, 'run', 0, degrees * 0.9)]
    expect(firstView(near).away).toBe(0)
    const far = [at(1, 'run', 0, 0), at(2, 'run', 0, 0.001), at(3, 'run', 0, degrees * 1.1)]
    expect(firstView(far).away).toBe(1)
  })
})
