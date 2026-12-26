// The heatmap's lines as one block of numbers (heatmap round 3): what the graphics card draws and what a click is
// looked up in. Made-up points at sea; a failure prints no place.
import { describe, expect, it } from 'vitest'
import { heatmapFeatures, type LineProps } from './heatmap'
import { mercator, packLines, underPointer, summaryInView, type Packed } from './heatLines'
import type { HeatmapLine } from '../api/heatmap'

const line = (workout_id: number, ...segments: [number, number][][]): HeatmapLine => ({ workout_id, sport: 'run', segments })
const pack = (light: HeatmapLine[], detail: HeatmapLine[] = []): Packed =>
  packLines(heatmapFeatures(light).features, heatmapFeatures(detail).features)
/** Each packed point's workout (its place in the order), whether it starts a line and whether it is a detailed one. */
const marks = (packed: Packed) => Array.from({ length: packed.count }, (_, i) => {
  const mark = packed.points[3 * i + 2]
  return [mark >>> 2, mark & 1, (mark >>> 1) & 1]
})

describe('the lines packed', () => {
  it('keep each workout\'s lines together, the light and the detailed ones, in the order given', () => {
    const packed = pack(
      [line(7, [[-30, 10], [-29.9, 10], [-29.8, 10]]), line(9, [[-30, 11], [-29, 11]])],
      [line(9, [[-29, 11], [-28, 11]]), line(7, [[-29.8, 10], [-29.7, 10]])])
    expect(packed.ids).toEqual([7, 9])
    expect(marks(packed)).toEqual([
      [0, 1, 0], [0, 0, 0], [0, 0, 0], [0, 1, 1], [0, 0, 1],
      [1, 1, 0], [1, 0, 0], [1, 1, 1], [1, 0, 1],
    ])
  })
  it('add a workout only the detailed answer holds, and hold nothing without lines', () => {
    expect(pack([line(7, [[-30, 10], [-29, 10]])], [line(8, [[-30, 10], [-29, 10]])]).ids).toEqual([7, 8])
    expect(pack([])).toMatchObject({ count: 0, ids: [] })
  })
  it('place a point on the mercator world: the middle in the middle, the date line at its edge', () => {
    expect(mercator(0, 0)).toEqual([0.5, 0.5])
    expect(mercator(-180, 0)[0]).toBe(0)
    expect(mercator(180, 0)[0]).toBe(0) // the same place as -180
    expect(mercator(190, 0)[0]).toBeCloseTo(10 / 360, 12)
    expect(mercator(0, 85.051129)[1]).toBeCloseTo(0, 6)
  })
})

// A flat map of 100 pixels a degree near the equator, its middle at -30, 0: x east, y south, 200 by 100 pixels.
const SCALE = 100
const at = (x: number, y: number) => mercator(-30 + (x - 100) / SCALE, -(y - 50) / SCALE)
const view = [at(0, 0), at(200, 0), at(200, 100), at(0, 100)]
const pointer = (x: number, y: number) => ({ at: at(x, y), right: at(x + 1, y), down: at(x, y + 1) })
const near = { line: 3, light: 6, detail: 4 }

describe('the lines under the pointer', () => {
  const packed = pack([
    line(1, [[-30.5, 0], [-29.5, 0]]), // through the middle, west to east
    line(2, [[-30.5, 0.01], [-29.5, 0.01]]), // a pixel above it
    line(3, [[-30.5, 0.05], [-29.5, 0.05]]), // five pixels above it
    line(4, [[-30.5, 0], [-29.5, 0]], [[-29.5, 0], [-30.5, 0]]), // the first one's way, out and back
  ])
  it('are the newest one drawn there, and how many workouts pass (each once)', () => {
    expect(underPointer(packed, pointer(100, 50), near)).toEqual({ id: 4, count: 4 })
    expect(underPointer(packed, pointer(100, 45), near)).toEqual({ id: 3, count: 4 })
    expect(underPointer(packed, pointer(100, 55), { ...near, light: 5.5 })).toBeNull()
  })
  it('are the newest one zoomed in too: an old workout all in the detailed box has no light line left', () => {
    // 1 is the older and has detailed lines only; 2 goes on outside the box, so its light line comes first.
    const way: [number, number][] = [[-30.5, 0], [-29.5, 0]]
    const light = heatmapFeatures([line(2, [[-29.5, 0], [-28, 0]])]).features
    const mixed = packLines(light, heatmapFeatures([line(1, way), line(2, way)]).features, [1, 2])
    expect(mixed.ids).toEqual([1, 2])
    expect(underPointer(mixed, pointer(100, 50), near)).toEqual({ id: 2, count: 2 })
    // One the light answer doesn't hold was left out of it as the oldest (its cap).
    expect(packLines(light, heatmapFeatures([line(9, way)]).features, [1, 2]).ids).toEqual([9, 2])
  })
  it('are none away from every line, past a line\'s end, or on an empty map', () => {
    expect(underPointer(packed, pointer(100, 80), near)).toBeNull()
    expect(underPointer(packed, pointer(160, 50), near)).toBeNull()
    expect(underPointer(pack([]), pointer(100, 50), near)).toBeNull()
  })
  it('are found across the date line', () => {
    const across = pack([line(5, [[179.9, 0], [-179.9, 0]])])
    const there = { at: mercator(-179.95, 0), right: mercator(-179.94, 0), down: mercator(-179.95, -0.01) }
    expect(underPointer(across, there, near)).toEqual({ id: 5, count: 1 })
  })
})

describe('what is said to be drawn', () => {
  const props = (id: number, segment: number): LineProps => ({ workout_id: id, sport: 'run', segment })
  it('is each workout with a line in view and how many of its segments are, the detailed ones alone too', () => {
    const packed = packLines(
      heatmapFeatures([
        line(1, [[-30.5, 0], [-29.5, 0]], [[-20, 0], [-19, 0]]), // one in view, one far east
        line(2, [[-30, 5], [-29, 5]]), // far north
        line(3, [[-40, 0.2], [-20, 0.2]]), // both ends outside, across the view
      ]).features,
      [{ type: 'Feature', properties: props(1, 0), geometry: { type: 'LineString', coordinates: [[-30, 0], [-29.9, 0]] } }])
    expect(summaryInView(packed, view)).toEqual({ all: '1:2,3:1', detail: '1:1' })
    expect(summaryInView(pack([]), view)).toEqual({ all: '', detail: '' })
  })
})
