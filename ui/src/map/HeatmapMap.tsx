// The heatmap (step 7c, phase C): one year's light lines of the outdoor workouts (or every year's), drawn see-through,
// so where the athlete goes often shows darker. Only what the server sends is drawn: training segments (never a cut
// stretch: a car drive or a lift) of outdoor workouts (never an indoor one). The sport is a filter of the lines given;
// the first view fits where most of them are (map/heatmap.ts, firstView: a trip far away is a zoom out away), or all
// of them when no place holds most (never the whole world while there are lines; across the date line its east runs
// past 180), and no position ever goes into the page's address (MapLibre's `hash` stays off). A click or a tap on a
// line opens its workout. The north arrow under the zoom buttons turns with the map; a click on it turns the map back
// to north (heatmap round 2). Loaded only through lazyPage: MapLibre's chunk (map/setup.ts).
//
// Heatmap round 2, the detailed lines: from DETAIL_ZOOM on (map/heatmap.ts), once the map has stood still a moment
// (SETTLE_MS), the page asks for the detailed lines of the view's box (api/heatmap.ts: a POST, the box in its body,
// never in an address), unless the last answer still covers the view. The answer's lines are drawn in place of the
// light ones where it covers: both are cut at its box's edge, the detailed ones drawn inside it and each answered
// workout's light line outside it (detailFeatures, lightFeatures), so they meet there; outside it, and below
// DETAIL_ZOOM, the light lines. While the next answer comes the last one stays where it covers, and a
// call the map no longer needs is cancelled. An answer that holds fewer workouts than pass there (capped: the newest
// are kept) leaves the others light, and the map says so.
//
// When the map has drawn it says so on its container, from what MapLibre rendered (the browser check reads it):
// data-map="ready", data-drawn-for (the year and sport it drew), data-drawn (each workout's id with how many of its
// segments are drawn, the light and the detailed ones together: ids and counts, never a place), data-lines (the
// workouts it was given for that sport); data-zoom (the zoom, to a tenth), data-detail ("off" below DETAIL_ZOOM,
// "loading" while no answer is drawn, "ready" when one is, "failed"), data-detail-drawn (the detailed layer's ids and
// counts), data-detail-points (the points of the answer drawn), data-light-replaced (the light points it replaced),
// data-detail-answers (how many answers were drawn so far). Counts only.
import { NavigationControl, type GeoJSONSource, type Map as MapLibreMap, type MapMouseEvent } from 'maplibre-gl'
import { useEffect, useRef, useState } from 'react'
import { ALL_YEARS, detailIsFor, useHeatmapDetail, type Heatmap, type HeatmapYear } from '../api/heatmap'
import type { Sport } from '../sport'
import {
  DETAIL_ZOOM, askedBox, covers, detailFeatures, drawnSummary, firstView, heatmapFeatures, lightFeatures, type Box,
} from './heatmap'
import { followSize, newMap } from './setup'

export const LINE_COLOUR = '#e11d48' // rose-600, as a workout's route
const LAYER = 'heatmap-lines'
const DETAIL = 'heatmap-detail'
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

const NOT_DRAWN: Drawn = {
  ready: false, drawnFor: '', drawn: '', lines: 0, detail: 'off', detailDrawn: '', detailPoints: 0, replaced: 0, answers: 0,
}

function viewOf(map: MapLibreMap): View {
  const bounds = map.getBounds()
  return { zoom: map.getZoom(), box: { south: bounds.getSouth(), west: bounds.getWest(), north: bounds.getNorth(), east: bounds.getEast() } }
}

function setLines(map: MapLibreMap, id: string, data: ReturnType<typeof heatmapFeatures>): void {
  const source = map.getSource(id)
  if (source !== undefined && 'setData' in source) (source as GeoJSONSource).setData(data)
}

/** A layer's rendered features, each segment named by its layer (drawnSummary counts the two layers' apart). */
function renderedOf(map: MapLibreMap, layer: string, name: string) {
  return map.queryRenderedFeatures({ layers: [layer] }).map((found) => ({
    properties: { workout_id: found.properties?.workout_id, segment: `${name}:${String(found.properties?.segment)}` },
  }))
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
  const year: HeatmapYear = data.year ?? ALL_YEARS
  const zoomedIn = view !== null && view.zoom >= DETAIL_ZOOM

  // The map itself, once: the world until the lines come. Two layers alike: the light lines and the detailed ones.
  useEffect(() => {
    if (container.current === null) return undefined
    const map = newMap(container.current, { center: [0, 20], zoom: 1 })
    // The north arrow under the zoom buttons (heatmap round 2): it turns with the map, and a click on it turns the
    // map back to north.
    map.addControl(new NavigationControl({ showCompass: true }), 'top-right')
    map.on('load', () => {
      for (const id of [LAYER, DETAIL]) {
        // No simplifying: a short line far out (a run on a trip, seen from home's zoom) stays a dot instead of
        // being left out of the tile.
        map.addSource(id, { type: 'geojson', data: heatmapFeatures([]), tolerance: 0 })
        map.addLayer({
          id, type: 'line', source: id,
          layout: { 'line-cap': 'round', 'line-join': 'round' },
          paint: { 'line-color': LINE_COLOUR, 'line-width': ['interpolate', ['linear'], ['zoom'], 4, 1.5, 14, 3],
            'line-opacity': 0.35 },
        })
      }
      // One handler for both layers: a click on either opens one workout (the detailed layer's first, on top).
      map.on('click', (event: MapMouseEvent) => {
        const id = map.queryRenderedFeatures(event.point, { layers: [DETAIL, LAYER] })[0]?.properties?.workout_id
        if (typeof id === 'number') latest.current.onOpen(id)
      })
      map.on('mousemove', (event: MapMouseEvent) => {
        const over = map.queryRenderedFeatures(event.point, { layers: [DETAIL, LAYER] }).length > 0
        map.getCanvas().style.cursor = over ? 'pointer' : ''
      })
      mapRef.current = map
      setLoaded(true)
    })
    const stop = followSize(map, container.current)
    return () => {
      mapRef.current = null
      stop()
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
    const cover = answer === undefined ? null : { box: answer.box, ids: new Set(answer.lines.map((line) => line.workout_id)) }
    const light = lightFeatures(data.lines, sport, cover)
    setLines(map, LAYER, light.features)
    setLines(map, DETAIL, answer === undefined ? heatmapFeatures([]) : detailFeatures(answer.lines, sport, answer.box))
    if (answer !== undefined && answer !== answers.current.last) answers.current = { last: answer, count: answers.current.count + 1 }
    const count = answers.current.count
    const drawnFor = `${data.year ?? ALL_YEARS}:${sport ?? 'all'}`
    const lines = new Set(data.lines.filter((line) => sport === null || line.sport === sport).map((line) => line.workout_id)).size
    const detailState: Drawn['detail'] = !zoomedIn ? 'off' : answer !== undefined ? 'ready' : detail.isError ? 'failed' : 'loading'
    map.once('idle', () => {
      // A view that has changed meanwhile, or a map that has gone, says nothing.
      if (!current || mapRef.current !== map) return
      setState({
        ready: true, drawnFor, lines,
        drawn: drawnSummary([...renderedOf(map, LAYER, 'light'), ...renderedOf(map, DETAIL, 'detail')]),
        detail: detailState,
        detailDrawn: drawnSummary(map.queryRenderedFeatures({ layers: [DETAIL] })),
        detailPoints: answer?.points ?? 0,
        replaced: light.replaced,
        answers: count,
      })
    })
    map.triggerRepaint()
    return () => { current = false }
  }, [data, sport, answer, zoomedIn, detail.isError, loaded])

  const zoom = view === null ? undefined : view.zoom.toFixed(1)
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
        data-zoom={zoom}
        data-detail={state.ready ? state.detail : undefined}
        data-detail-drawn={state.ready ? state.detailDrawn : undefined}
        data-detail-points={state.ready ? state.detailPoints : undefined}
        data-light-replaced={state.ready ? state.replaced : undefined}
        data-detail-answers={state.ready ? state.answers : undefined}
        className="h-[28rem] w-full overflow-hidden rounded-lg ring-1 ring-zinc-950/10 sm:h-[36rem] dark:ring-white/10"
      />
      {answer?.capped === true && (
        <p className="mt-3 rounded-lg bg-zinc-50 px-4 py-3 text-sm/6 text-zinc-700 ring-1 ring-zinc-950/5 dark:bg-white/5 dark:text-zinc-300 dark:ring-white/10"
          data-heatmap-state="detail-capped">
          More workouts pass here than one detailed view holds: the newest are drawn in detail, the others stay light.
          Zoom in further, or pick a year.
        </p>
      )}
    </>
  )
}
