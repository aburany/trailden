// The heatmap (step 7c, phase C): one year's light lines of the outdoor workouts (or every year's), a place's colour
// saying how many workouts pass there (heatmap round 3: heatLayer.ts draws them, heatScale.ts says which colour, the
// legend under the map too). Only what the server sends is drawn: training segments (never a cut stretch: a car drive
// or a lift) of outdoor workouts (never an indoor one). The sport is a filter of the lines given; the first view fits
// where most of them are (map/heatmap.ts, firstView: a trip far away is a zoom out away), or all of them when no
// place holds most (never the whole world while there are lines; across the date line its east runs past 180), and no
// position ever goes into the page's address (MapLibre's `hash` stays off). A click or a tap on a line opens its
// workout, the newest where several pass. The north arrow under the zoom buttons turns with the map; a click on it
// turns the map back to north (heatmap round 2). Loaded only through lazyPage: MapLibre's chunk (map/setup.ts).
//
// The map under the lines is the app's, paler (a white veil over everything but its names), and the lines lie under the
// names: on this page only.
//
// When the graphics card can't draw the count (heatLayer.ts says so), the lines are drawn as before round 3: MapLibre's
// own, all in one see-through red, on the plain map, without a legend. A lost graphics context comes back by itself: the
// layer is put on the map again; until then the page says so. A browser that can't draw a map at all (MapLibre needs
// WebGL 2) gets a sentence in the map's place.
//
// Heatmap round 2, the detailed lines: from DETAIL_ZOOM on (map/heatmap.ts), once the map has stood still a moment
// (SETTLE_MS), the page asks for the detailed lines of the view's box (api/heatmap.ts: a POST, the box in its body,
// never in an address), unless the last answer still covers the view. The answer's lines are drawn in place of the
// light ones where it covers: both are cut at its box's edge, the detailed ones drawn inside it and each answered
// workout's light line outside it (detailFeatures, lightFeatures), so they meet there, counted together as one
// picture; outside it, and below DETAIL_ZOOM, the light lines. While the next answer comes the last one stays where it
// covers, and a call the map no longer needs is cancelled. An answer that holds fewer workouts than pass there (capped:
// the newest are kept) leaves the others light, and the map says so.
//
// When the map has drawn it says so on its container, from the block of lines it drew and where the map is (the
// browser check reads it, and the colours from the picture): data-map="ready", data-drawn-for (the year and sport it
// drew), data-drawn (each workout with a line in view, with how many of its segments are, the light and the detailed ones
// together: ids and counts, never a place), data-lines (the workouts it was given for that sport); data-colour ("count",
// or "lines" for the plain ones), data-scale-top (from how many workouts on a place is darkest); data-zoom (the zoom, to a
// tenth), data-detail ("off" below DETAIL_ZOOM, "loading" while no answer is drawn, "ready" when one is, "failed"),
// data-detail-drawn (the detailed lines' ids and counts), data-detail-points (the points of the answer drawn),
// data-light-replaced (the light points it replaced), data-detail-answers (how many answers were drawn so far); and
// data-under, how many workouts pass under the pointer ("" where no line is). Counts only.
import { NavigationControl, type GeoJSONSource, type LngLat, type Map as MapLibreMap, type MapMouseEvent, type Point } from 'maplibre-gl'
import type { FeatureCollection, LineString } from 'geojson'
import { useEffect, useMemo, useRef, useState } from 'react'
import { ALL_YEARS, detailIsFor, useHeatmapDetail, type Heatmap, type HeatmapYear } from '../api/heatmap'
import type { Sport } from '../sport'
import { HEATMAP_BOX, LEGEND_BOX } from './box'
import { HeatLayer, countedAt, widthAt, worldPixel } from './heatLayer'
import { mercator, packLines, summaryInView, underPointer, type Packed } from './heatLines'
import {
  DETAIL_ZOOM, askedBox, covers, detailFeatures, firstView, lightFeatures, type Box, type LineProps,
} from './heatmap'
import { legendGradient, legendOf, topOf } from './heatScale'
import { followSize, newMap } from './setup'

const LINE_COLOUR = '#e11d48' // rose-600: the plain lines
const LAYER = 'heatmap-lines'
const VEIL = 'heatmap-veil'
/** How much white lies over the map under the lines (0 to 1). */
const VEIL_OPACITY = 0.45
/** The streets' names: grey with hardly an edge in the app's map, so lost on a dark line. Here they get a white edge. */
const STREET_NAMES = ['highway-name-minor', 'highway-name-major']
/** How far from a line, past its own edge, a click or a tap still means it (CSS pixels). */
const REACH_PX = 3
// Room on the right for the zoom buttons (top right), so no line starts under them.
const FIT = { padding: { top: 40, bottom: 40, left: 40, right: 56 }, maxZoom: 14, animate: false } as const
// How long the map must stand still before the detailed lines of its view are asked for: a drag, a zoom or a run of
// arrow keys ends with one call, not one a frame.
const SETTLE_MS = 250

type View = { zoom: number; box: Box }
type Drawn = {
  ready: boolean
  drawnFor: string
  drawn: string
  lines: number
  detail: 'off' | 'loading' | 'ready' | 'failed'
  detailDrawn: string
  detailPoints: number
  replaced: number
  answers: number
}
/** How the lines are drawn: counted (round 3), or the plain see-through lines when the graphics card can't. */
type Colour = 'count' | 'lines'

const NOT_DRAWN: Drawn = {
  ready: false, drawnFor: '', drawn: '', lines: 0, detail: 'off', detailDrawn: '', detailPoints: 0, replaced: 0, answers: 0,
}

function viewOf(map: MapLibreMap): View {
  const bounds = map.getBounds()
  return { zoom: map.getZoom(), box: { south: bounds.getSouth(), west: bounds.getWest(), north: bounds.getNorth(), east: bounds.getEast() } }
}

const NOTHING: Packed = packLines([], [])

/** A point of the map's canvas as a place on the mercator world, its longitude not brought back into one turn. */
function placeOf(at: LngLat): [number, number] {
  return [(at.lng + 180) / 360, mercator(at.lng, at.lat)[1]]
}

/** The places of the canvas's corners, in their order round it. */
function cornersOf(map: MapLibreMap): [number, number][] {
  const { clientWidth: w, clientHeight: h } = map.getCanvas()
  return ([[0, 0], [w, 0], [w, h], [0, h]] as [number, number][]).map((corner) => placeOf(map.unproject(corner)))
}

/** The workout under `point` (the newest one) and how many pass there. */
function under(map: MapLibreMap, packed: Packed, point: Point): { id: number; count: number } | null {
  const [at, right, down] = ([[0, 0], [1, 0], [0, 1]] as const).map(([x, y]) => placeOf(map.unproject([point.x + x, point.y + y])))
  // On a tilted map everything is larger near by and smaller far off: the lines, and so their reach.
  const larger = worldPixel(map.getZoom()) / Math.hypot(right[0] - at[0], right[1] - at[1])
  const { light, detail } = countedAt(map.getZoom(), map.getCenter().lat)
  return underPointer(packed, { at, right, down },
    { line: widthAt(map.getZoom()) / 2 + REACH_PX, light: light * larger, detail: detail * larger })
}

/** The lines as before round 3: MapLibre's own, all in one see-through red. */
function plainLines(map: MapLibreMap, features: FeatureCollection<LineString, LineProps>): void {
  const source = map.getSource(LAYER)
  if (source !== undefined) {
    (source as GeoJSONSource).setData(features)
    return
  }
  // No simplifying: a short line far out (a run on a trip, seen from home's zoom) stays a dot instead of being left
  // out of the tile.
  map.addSource(LAYER, { type: 'geojson', data: features, tolerance: 0 })
  map.addLayer({
    id: LAYER, type: 'line', source: LAYER,
    layout: { 'line-cap': 'round', 'line-join': 'round' },
    paint: { 'line-color': LINE_COLOUR, 'line-width': ['interpolate', ['linear'], ['zoom'], 4, 1.5, 14, 3], 'line-opacity': 0.35 },
  })
}

/** The paler map and the counted lines on it, under the map's names. Nothing when they are there already. */
function countedLines(map: MapLibreMap, layer: HeatLayer): void {
  // The names are the symbols on top of everything else (an earlier one, the one-way arrows, lies among the roads).
  const layers = map.getStyle().layers
  let first = layers.length
  while (first > 0 && layers[first - 1].type === 'symbol') first -= 1
  const names = layers[first]?.id
  if (map.getLayer(VEIL) === undefined) {
    map.addLayer({ id: VEIL, type: 'background', paint: { 'background-color': '#ffffff', 'background-opacity': VEIL_OPACITY } }, names)
  }
  if (map.getLayer(layer.id) === undefined) map.addLayer(layer, names)
  for (const id of STREET_NAMES) {
    if (map.getLayer(id) === undefined) continue
    map.setPaintProperty(id, 'text-color', '#444444')
    map.setPaintProperty(id, 'text-halo-color', '#ffffff')
    map.setPaintProperty(id, 'text-halo-width', 1.5)
  }
}

/** What the colours mean: the scale with a few counts at their places. */
function Legend({ top }: { top: number }) {
  const ticks = legendOf(top)
  return (
    <div className={`${LEGEND_BOX} text-sm/6 text-zinc-700 dark:text-zinc-300`} data-heatmap-legend={ticks.map((tick) => tick.label).join(' ')}>
      <p>Workouts that pass a place</p>
      <div className="mt-1 max-w-xs">
        <div className="rounded-full bg-white ring-1 ring-zinc-950/10 dark:ring-white/10">
          <div className="h-2.5 rounded-full" style={{ backgroundImage: legendGradient() }} />
        </div>
        <div className="relative mt-1 h-6 tabular-nums">
          {ticks.map((tick, i) => (
            <span key={tick.count} style={{ left: `${tick.at * 100}%` }}
              className={`absolute ${i === 0 ? '' : i === ticks.length - 1 ? '-translate-x-full' : '-translate-x-1/2'}`}>
              {tick.label}
            </span>
          ))}
        </div>
      </div>
    </div>
  )
}

export default function HeatmapMap({ data, sport, onOpen }: {
  data: Heatmap
  sport: Sport | null
  onOpen: (workoutId: number) => void
}) {
  const container = useRef<HTMLDivElement>(null)
  const mapRef = useRef<MapLibreMap | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [state, setState] = useState<Drawn>(NOT_DRAWN)
  const [view, setView] = useState<View | null>(null)
  const [ask, setAsk] = useState<{ box: Box; zoom: number } | null>(null)
  const latest = useRef({ onOpen })
  latest.current = { onOpen }
  const [colour, setColour] = useState<Colour>('count')
  const layerRef = useRef<HeatLayer | null>(null)
  const drawnRef = useRef<Packed>(NOTHING)
  const [noMap, setNoMap] = useState(false) // MapLibre can't start in this browser
  const [lost, setLost] = useState(false) // the graphics context is gone (for now)
  const year: HeatmapYear = data.year ?? ALL_YEARS
  // The workouts given for the sport: what the scale depends on, never on where the map is.
  const shownLines = useMemo(() => new Set(data.lines.filter((line) => sport === null || line.sport === sport)
    .map((line) => line.workout_id)).size, [data, sport])
  const zoomedIn = view !== null && view.zoom >= DETAIL_ZOOM

  // The map itself, once: the world until the lines come.
  useEffect(() => {
    const element = container.current
    if (element === null) return undefined
    let map: MapLibreMap
    try {
      map = newMap(element, { center: [0, 20], zoom: 1 })
    } catch {
      setNoMap(true)
      return undefined
    }
    // The north arrow under the zoom buttons (heatmap round 2): it turns with the map, and a click on it turns the
    // map back to north.
    map.addControl(new NavigationControl({ showCompass: true }), 'top-right')
    const layer = new HeatLayer(LAYER, () => setTimeout(() => { // not while MapLibre is drawing
      if (mapRef.current !== map) return
      for (const id of [LAYER, VEIL]) if (map.style && map.getLayer(id) !== undefined) map.removeLayer(id)
      setColour('lines')
    }))
    layerRef.current = layer
    map.on('load', () => {
      map.on('click', (event: MapMouseEvent) => {
        const found = under(map, drawnRef.current, event.point)
        if (found !== null) latest.current.onOpen(found.id)
      })
      map.on('mousemove', (event: MapMouseEvent) => {
        if (map.isMoving()) return // a drag, a zoom: nothing is pointed at
        const found = under(map, drawnRef.current, event.point)
        map.getCanvas().style.cursor = found === null ? '' : 'pointer'
        element.dataset.under = found === null ? '' : String(found.count)
      })
      mapRef.current = map
      setLoaded(true)
    })
    // The browser took the graphics card away (it slept, too many maps): MapLibre builds its map again when it is
    // back, but not our layer: the lines are put on it again (below, once `lost` is over).
    map.on('webglcontextlost', () => {
      layer.free()
      setLost(true)
    })
    map.on('style.load', () => setLost(false))
    const stop = followSize(map, element)
    return () => {
      mapRef.current = null
      layerRef.current = null
      drawnRef.current = NOTHING
      stop()
      layer.free()
      map.remove()
    }
  }, [])

  // Where the map is: below DETAIL_ZOOM at once (the light lines come back), at or above it once the map has stood
  // still for SETTLE_MS. A zoom and a box, kept in memory only.
  useEffect(() => {
    const map = mapRef.current
    if (map === null || !loaded) return undefined
    let timer: ReturnType<typeof setTimeout> | undefined
    const moved = () => {
      clearTimeout(timer)
      const now = viewOf(map)
      if (now.zoom < DETAIL_ZOOM) setView(now)
      else timer = setTimeout(() => { if (mapRef.current === map) setView(viewOf(map)) }, SETTLE_MS)
    }
    const moving = () => clearTimeout(timer) // only once the map has stopped
    map.on('movestart', moving)
    map.on('moveend', moved)
    moved()
    return () => {
      map.off('movestart', moving)
      map.off('moveend', moved)
      clearTimeout(timer)
    }
  }, [loaded])

  // The detailed lines: asked for the view's box when zoomed in and the last answer doesn't cover the view (or it
  // was capped and the map has been zoomed in a whole step since: fewer lines may pass there now).
  const detail = useHeatmapDetail(ask === null ? null : { year, sport, box: ask.box })
  const answer = ask !== null && zoomedIn && detailIsFor(detail.data, year, sport) ? detail.data : undefined
  const shown = useRef(answer)
  shown.current = answer
  useEffect(() => {
    if (view === null || view.zoom < DETAIL_ZOOM) {
      setAsk(null)
      return
    }
    const last = shown.current
    setAsk((asked) => {
      const stays = asked !== null && last !== undefined && covers(last.box, view.box)
        && !(last.capped && view.zoom >= asked.zoom + 1)
      return stays ? asked : { box: askedBox(view.box), zoom: view.zoom }
    })
  }, [view])

  // The fit: when the year or the sport changes (and when the first lines of a view come). Lines that arrive later
  // (a pending one worked out) are added where the athlete is looking, so a pan or a zoom isn't thrown away.
  const fitted = useRef<string | null>(null)
  useEffect(() => {
    const map = mapRef.current
    if (map === null || !loaded) return
    const drawnFor = `${data.year ?? ALL_YEARS}:${sport ?? 'all'}`
    const { bounds } = firstView(data.lines, sport)
    if (bounds === null) {
      map.jumpTo({ center: [0, 20], zoom: 1 }) // nothing to draw: the world
      fitted.current = null
    } else if (fitted.current !== drawnFor) {
      map.resize() // the words over the map may have grown or gone by a line with this very view
      map.fitBounds(bounds, FIT)
      fitted.current = drawnFor
    }
  }, [data, sport, loaded])

  // What is drawn: the light lines, cut where the detailed answer covers, and the detailed ones; said once the map
  // is idle.
  const answers = useRef<{ last: unknown; count: number }>({ last: undefined, count: 0 })
  useEffect(() => {
    const map = mapRef.current
    if (map === null || !loaded) return undefined
    let current = true
    setState(NOT_DRAWN)
    if (lost) return undefined // no map to put anything on
    const cover = answer === undefined ? null : { box: answer.box, ids: new Set(answer.lines.map((line) => line.workout_id)) }
    const light = lightFeatures(data.lines, sport, cover)
    const detailed = answer === undefined ? [] : detailFeatures(answer.lines, sport, answer.box).features
    const packed = packLines(light.features.features, detailed, data.lines.map((line) => line.workout_id))
    drawnRef.current = packed
    if (colour === 'count' && layerRef.current !== null) {
      layerRef.current.setLines(packed, topOf(shownLines))
      countedLines(map, layerRef.current)
    } else {
      plainLines(map, { type: 'FeatureCollection', features: [...light.features.features, ...detailed] })
    }
    if (answer !== undefined && answer !== answers.current.last) answers.current = { last: answer, count: answers.current.count + 1 }
    const count = answers.current.count
    const drawnFor = `${data.year ?? ALL_YEARS}:${sport ?? 'all'}`
    const detailState: Drawn['detail'] = !zoomedIn ? 'off' : answer !== undefined ? 'ready' : detail.isError ? 'failed' : 'loading'
    void map.once('idle', () => {
      // A view that has changed meanwhile, or a map that has gone, says nothing.
      if (!current || mapRef.current !== map) return
      const said = summaryInView(packed, cornersOf(map))
      setState({
        ready: true, drawnFor, lines: shownLines, drawn: said.all, detail: detailState, detailDrawn: said.detail,
        detailPoints: answer?.points ?? 0, replaced: light.replaced, answers: count,
      })
    })
    map.triggerRepaint()
    return () => { current = false }
  }, [data, sport, answer, zoomedIn, detail.isError, loaded, colour, lost, shownLines])

  const zoom = view === null ? undefined : view.zoom.toFixed(1)
  const note = 'mt-3 rounded-lg bg-zinc-50 px-4 py-3 text-sm/6 text-zinc-700 ring-1 ring-zinc-950/5 dark:bg-white/5 dark:text-zinc-300 dark:ring-white/10'
  if (noMap) {
    return (
      <p className={note} data-heatmap-state="no-map">
        This browser can&apos;t draw the map: it needs WebGL 2, which is missing or switched off here.
      </p>
    )
  }
  return (
    <>
      <div
        ref={container}
        role="region"
        aria-label="Map of where the workouts went"
        data-map={state.ready ? 'ready' : 'loading'}
        data-drawn-for={state.ready ? state.drawnFor : undefined}
        data-drawn={state.ready ? state.drawn : undefined}
        data-lines={state.ready ? state.lines : undefined}
        data-colour={state.ready ? colour : undefined}
        data-scale-top={state.ready && colour === 'count' ? topOf(state.lines) : undefined}
        data-zoom={zoom}
        data-detail={state.ready ? state.detail : undefined}
        data-detail-drawn={state.ready ? state.detailDrawn : undefined}
        data-detail-points={state.ready ? state.detailPoints : undefined}
        data-light-replaced={state.ready ? state.replaced : undefined}
        data-detail-answers={state.ready ? state.answers : undefined}
        className={`${HEATMAP_BOX} overflow-hidden ring-1 ring-zinc-950/10 dark:ring-white/10`}
      />
      {colour === 'count' && shownLines > 0 && <Legend top={topOf(shownLines)} />}
      {lost && (
        <p className={note} data-heatmap-state="map-lost">
          The browser has stopped drawing the map. It comes back by itself as a rule; if it doesn&apos;t, load the page
          again.
        </p>
      )}
      {answer?.capped === true && (
        <p className={note} data-heatmap-state="detail-capped">
          More workouts pass here than one detailed view holds: the newest are drawn in detail, the others stay light.
          Zoom in further, or pick a year.
        </p>
      )}
    </>
  )
}
