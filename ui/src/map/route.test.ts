import { describe, expect, it } from 'vitest'
import type { RouteSegment } from '../api/workout'
import { pointAt, routeBounds, routeLayers } from './route'

// Made-up points (not a place anyone lives): longitude first, as the server sends them.
const RUN: RouteSegment = { kind: 'route', coordinates: [[1, 1], [1.001, 1.001], [1.002, 1.001]], seconds: [0, 10, 20] }
const CAR: RouteSegment = { kind: 'cut', coordinates: [[1.002, 1.001], [1.01, 1.01]], seconds: [20, 50] }
const BACK: RouteSegment = { kind: 'route', coordinates: [[1.01, 1.01], [1.011, 1.012]], seconds: [50, 60] }

function close(found: [number, number] | null, want: [number, number]) {
  expect(found).not.toBeNull()
  expect(found?.[0]).toBeCloseTo(want[0], 9)
  expect(found?.[1]).toBeCloseTo(want[1], 9)
}

describe('a route as the map draws it', () => {
  it('splits the training segments from the cut ones, and marks the start and the finish', () => {
    const layers = routeLayers([RUN, CAR, BACK])
    expect(layers.training.geometry.coordinates).toEqual([RUN.coordinates, BACK.coordinates])
    expect(layers.cut.geometry.coordinates).toEqual([CAR.coordinates])
    // The finish first: the start is drawn over it where a loop ends where it began.
    expect(layers.ends.features.map((f) => [f.properties.end, f.geometry.coordinates])).toEqual([
      ['finish', [1.011, 1.012]], ['start', [1, 1]]])
  })

  it('ends where a car drive home ends', () => {
    const layers = routeLayers([RUN, CAR])
    expect(layers.ends.features[0].geometry.coordinates).toEqual([1.01, 1.01])
    expect(layers.training.geometry.coordinates).toHaveLength(1)
  })

  it('has nothing to mark without segments', () => {
    const layers = routeLayers([])
    expect(layers.ends.features).toEqual([])
    expect(layers.cut.geometry.coordinates).toEqual([])
  })

  it('gives MapLibre the box as west-south and east-north, past 180 too', () => {
    expect(routeBounds({ south: -1, west: 179.5, north: 1, east: 180.5 })).toEqual([[179.5, -1], [180.5, 1]])
  })

  it('widens the box to hold a car drive, never for a training segment', () => {
    const box = { south: 1, west: 1, north: 1.001, east: 1.002 }
    expect(routeBounds(box, [RUN, CAR, BACK])).toEqual([[1, 1], [1.01, 1.01]])
    expect(routeBounds(box, [RUN, BACK])).toEqual([[1, 1], [1.002, 1.001]]) // the box is the server's
  })

  it('finds where the route was at a second, between its points or at the nearer end of a gap', () => {
    expect(pointAt([RUN, CAR, BACK], 0)).toEqual([1, 1])
    close(pointAt([RUN, CAR, BACK], 5), [1.0005, 1.0005])
    close(pointAt([RUN, CAR, BACK], 35), [1.006, 1.0055]) // half way through the car drive
    expect(pointAt([RUN], 500)).toEqual([1.002, 1.001]) // past the end: its last point
    expect(pointAt([], 10)).toBeNull()
    const paused: RouteSegment = { kind: 'route', coordinates: [[2, 2], [2.001, 2]], seconds: [100, 110] }
    expect(pointAt([RUN, paused], 30)).toEqual([1.002, 1.001]) // nearer the first segment's end
    expect(pointAt([RUN, paused], 90)).toEqual([2, 2]) // nearer the next segment's start
  })
})
