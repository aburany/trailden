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

  it('fits where most lines are, and counts the ones far from there', () => {
    expect(firstView(year)).toEqual({ bounds: [[-30, 10], [-28.98, 10.51]], away: 1 })
    expect(firstView(year, 'ride')).toEqual({ bounds: [[-29, 10.5], [-28.98, 10.51]], away: 0 })
    expect(firstView([])).toEqual({ bounds: null, away: 0 })
  })
  it('keeps a line within NEAR_KM of the middle, and leaves one beyond it out', () => {
    const degrees = NEAR_KM / 111.2 // along a meridian at the equator
    const near = [at(1, 'run', 0, 0), at(2, 'run', 0, 0.001), at(3, 'run', 0, degrees * 0.9)]
    expect(firstView(near).away).toBe(0)
    const far = [at(1, 'run', 0, 0), at(2, 'run', 0, 0.001), at(3, 'run', 0, degrees * 1.1)]
    expect(firstView(far).away).toBe(1)
  })
})
