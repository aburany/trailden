// The heatmap's lines as the map draws them (step 7c, phase C): one feature a training segment, with ids only; the
// bounds of what is drawn; what the map says it drew (ids and counts, never a place). Made-up points at sea.
import { describe, expect, it } from 'vitest'
import type { HeatmapLine } from '../api/heatmap'
import {
  DETAIL_SPAN_MAX, NEAR_KM, askedBox, covers, detailFeatures, drawnSummary, firstView, heatmapFeatures, lightFeatures,
  linesBounds, sportsOf, type Box,
} from './heatmap'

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
    // Heatmap round 2: the light and the detailed layers together, a segment named by its layer.
    expect(drawnSummary([
      { properties: { workout_id: 7, segment: 'light:0' } }, { properties: { workout_id: 7, segment: 'detail:0' } },
      { properties: { workout_id: 7, segment: 'light:0' } }, { properties: { workout_id: 8, segment: 'detail:1' } },
    ])).toBe('7:2,8:1')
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

// Heatmap round 2: zoomed in, the page asks for the detailed lines of the view's box (map/HeatmapMap.tsx). Made-up
// boxes at sea.
describe('the box the page asks detailed lines for', () => {
  const box = (south: number, west: number, north: number, east: number): Box => ({ south, west, north, east })
  it('is the view\'s box, its west within -180 to 180', () => {
    // Eighths of a degree: whole turns added or taken away leave them exact.
    expect(askedBox(box(10, -30, 10.125, -29.875))).toEqual(box(10, -30, 10.125, -29.875))
    expect(askedBox(box(10, 330, 10.125, 330.125))).toEqual(box(10, -30, 10.125, -29.875)) // a turn east
    expect(askedBox(box(10, -390, 10.125, -389.875))).toEqual(box(10, -30, 10.125, -29.875)) // a turn west
    const across = askedBox(box(-25, 179.95, -24.95, 180.05)) // across the date line: east past 180
    expect([across.west, across.east]).toEqual([179.95, 180.05])
  })
  it('is at most DETAIL_SPAN_MAX each way, around the view\'s middle (a tilted view, a very large screen)', () => {
    const asked = askedBox(box(10, -31, 12, -29))
    expect(asked.north - asked.south < DETAIL_SPAN_MAX && asked.east - asked.west < DETAIL_SPAN_MAX).toBe(true)
    expect(asked.north - asked.south > DETAIL_SPAN_MAX * 0.9 && asked.east - asked.west > DETAIL_SPAN_MAX * 0.9).toBe(true)
    expect(Math.abs((asked.north + asked.south) / 2 - 11) < 1e-9 && Math.abs((asked.west + asked.east) / 2 + 30) < 1e-9).toBe(true)
    const tall = askedBox(box(80, 10, 89.9, 10.1)) // near a pole: still within -90 to 90
    expect(tall.north <= 90 && tall.north - tall.south < DETAIL_SPAN_MAX).toBe(true)
  })
  it('is answered for a box that covers the view, or not; a turn apart counts', () => {
    const answered = box(10, -30.1, 10.2, -29.8)
    expect(covers(answered, box(10.05, -30, 10.15, -29.9))).toBe(true)
    expect(covers(answered, box(10.05, -30, 10.25, -29.9))).toBe(false) // past its north
    expect(covers(answered, box(10.05, -30.2, 10.15, -29.9))).toBe(false) // past its west
    expect(covers(answered, box(10.05, 330, 10.15, 330.1))).toBe(true) // the same place a turn east
    expect(covers(box(-25, 179.9, -24.9, 180.2), box(-24.98, -179.95, -24.92, -179.85))).toBe(true) // across the date line
  })
})

describe('the light lines where the detailed ones are drawn', () => {
  // A made-up line at sea: in from the west, three points inside the box, out to the east, back in, out again; and
  // a segment that never comes near. Another workout wholly inside the box.
  const box: Box = { south: 9, west: -31, north: 11, east: -29 }
  const crossing: HeatmapLine = {
    workout_id: 5, sport: 'run',
    segments: [
      [[-32, 10], [-30.5, 10], [-30, 10], [-29.5, 10], [-28, 10], [-29.5, 10.5], [-27, 10.5]],
      [[-32, 20], [-31.5, 20]],
    ],
  }
  const inside: HeatmapLine = { workout_id: 6, sport: 'ride', segments: [[[-29.8, 10.2], [-29.6, 10.3]]] }
  // Points to nine decimals: a cut at the box's edge is worked out, not stored.
  const shape = (found: { features: ReturnType<typeof heatmapFeatures> }) =>
    found.features.features.map((f) => [f.properties.workout_id, f.properties.segment,
      f.geometry.coordinates.map(([lon, lat]) => [Number(lon.toFixed(9)), Number(lat.toFixed(9))])])
  const third = Number((10 + 1 / 3).toFixed(9))

  it('cuts every light line of the answer at the box\'s edge: nothing of it is drawn inside (each part still its segment\'s)', () => {
    const found = lightFeatures([crossing, inside], null, { box, ids: new Set([5, 6]) })
    expect(shape(found)).toEqual([
      [5, 0, [[-32, 10], [-31, 10]]], // in to the box's west edge
      [5, 0, [[-29, 10], [-28, 10], [-29, third]]], // out of its east edge and back to it
      [5, 0, [[-29, 10.5], [-27, 10.5]]], // out again
      [5, 1, [[-32, 20], [-31.5, 20]]], // never near
    ]) // the ride inside the box: nothing light left
    expect(found.replaced).toBe(6) // the light points inside: four of the run's and the ride's two
  })
  it('leaves nothing inside of a piece that crosses the box with both ends outside, or of a piece across a corner', () => {
    const across: HeatmapLine = { workout_id: 7, sport: 'run', segments: [[[-33, 10], [-27, 10]], [[-31.5, 10.5], [-30.5, 11.5]]] }
    expect(shape(lightFeatures([across], null, { box, ids: new Set([7]) }))).toEqual([
      [7, 0, [[-33, 10], [-31, 10]]], [7, 0, [[-29, 10], [-27, 10]]],
      [7, 1, [[-31.5, 10.5], [-30.5, 11.5]]], // touches the corner only: nothing of it inside, kept whole
    ])
  })
  it('cuts only the workouts the detailed answer holds (capped, or a line it lacks), and nothing without one', () => {
    const found = lightFeatures([crossing, inside], null, { box, ids: new Set([6]) })
    expect(shape(found)).toEqual([[5, 0, crossing.segments[0]], [5, 1, crossing.segments[1]]])
    expect(found.replaced).toBe(2)
    const none = lightFeatures([crossing, inside], null, null)
    expect(none.features).toEqual(heatmapFeatures([crossing, inside]))
    expect(none.replaced).toBe(0)
    expect(shape(lightFeatures([crossing, inside], 'ride', { box, ids: new Set([5, 6]) }))).toEqual([])
  })
  it('cuts the same where the box is a turn away (the map asked from another copy of the world)', () => {
    const turned = { ...box, west: box.west + 360, east: box.east + 360 }
    expect(shape(lightFeatures([crossing], null, { box: turned, ids: new Set([5]) }))).toEqual(
      shape(lightFeatures([crossing], null, { box, ids: new Set([5]) })))
  })
  it('draws the detailed lines inside the box only, cut at its edge where the light ones meet them', () => {
    // The server sends whole pieces that meet the box (every point a stored one): the map draws their inside part.
    const found = detailFeatures([crossing], null, box)
    expect(shape({ features: found })).toEqual([
      [5, 0, [[-31, 10], [-30.5, 10], [-30, 10], [-29.5, 10], [-29, 10]]],
      [5, 0, [[-29, third], [-29.5, 10.5], [-29, 10.5]]],
    ])
    expect(shape({ features: detailFeatures([crossing], 'ride', box) })).toEqual([])
    const turned = { ...box, west: box.west - 360, east: box.east - 360 }
    expect(shape({ features: detailFeatures([crossing], null, turned) })).toEqual(shape({ features: found }))
  })
})
