// The heatmap (step 7c, phase C): one year's light lines of the outdoor workouts, drawn see-through, so where the
// athlete goes often shows darker. Only what the server sends is drawn: training segments (never a cut stretch:
// a car drive or a lift) of outdoor workouts (never an indoor one). The sport is a filter of the lines given; the
// first view fits where most of them are (map/heatmap.ts, firstView: a trip far away is a zoom out away), or all
// of them when no place holds most (never the whole world while there are lines; across the date line its east
// runs past 180), and no position ever goes into the page's address (MapLibre's `hash` stays off). A click or a tap on a line opens its
// workout. Loaded only through lazyPage: MapLibre's chunk (map/setup.ts).
//
// When the map has drawn it says so on its container, from what MapLibre rendered (the browser check reads it):
// data-map="ready", data-drawn-for (the year and sport it drew), data-drawn (each workout's id with how many of
// its segments are drawn: ids and counts, never a place), data-lines (the workouts it was given for that sport).
import { NavigationControl, type Map as MapLibreMap, type MapMouseEvent } from 'maplibre-gl'
import { useEffect, useRef, useState } from 'react'
import type { Heatmap } from '../api/heatmap'
import type { Sport } from '../sport'
import { drawnSummary, firstView, heatmapFeatures } from './heatmap'
import { followSize, newMap } from './setup'

export const LINE_COLOUR = '#e11d48' // rose-600, as a workout's route
const LAYER = 'heatmap-lines'
// Room on the right for the zoom buttons (top right), so no line starts under them.
const FIT = { padding: { top: 40, bottom: 40, left: 40, right: 56 }, maxZoom: 14, animate: false } as const

type Drawn = { ready: boolean; drawnFor: string; drawn: string; lines: number }

const NOT_DRAWN: Drawn = { ready: false, drawnFor: '', drawn: '', lines: 0 }

export default function HeatmapMap({ data, sport, onOpen }: {
  data: Heatmap
  sport: Sport | null
  onOpen: (workoutId: number) => void
}) {
  const container = useRef<HTMLDivElement>(null)
  const mapRef = useRef<MapLibreMap | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [state, setState] = useState<Drawn>(NOT_DRAWN)
  const latest = useRef({ onOpen })
  latest.current = { onOpen }

  // The map itself, once: the world until the lines come.
  useEffect(() => {
    if (container.current === null) return undefined
    const map = newMap(container.current, { center: [0, 20], zoom: 1 })
    map.addControl(new NavigationControl({ showCompass: false }), 'top-right')
    map.on('load', () => {
      // No simplifying: a short line far out (a run on a trip, seen from home's zoom) stays a dot instead of
      // being left out of the tile.
      map.addSource(LAYER, { type: 'geojson', data: heatmapFeatures([]), tolerance: 0 })
      map.addLayer({
        id: LAYER, type: 'line', source: LAYER,
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: { 'line-color': LINE_COLOUR, 'line-width': ['interpolate', ['linear'], ['zoom'], 4, 1.5, 14, 3],
          'line-opacity': 0.35 },
      })
      map.on('click', LAYER, (event: MapMouseEvent & { features?: { properties: Record<string, unknown> | null }[] }) => {
        const id = event.features?.[0]?.properties?.workout_id
        if (typeof id === 'number') latest.current.onOpen(id)
      })
      map.on('mouseenter', LAYER, () => { map.getCanvas().style.cursor = 'pointer' })
      map.on('mouseleave', LAYER, () => { map.getCanvas().style.cursor = '' })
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

  // The lines of the year and the sport: drawn, and what was drawn said once the map is idle. The map fits the
  // lines when the year or the sport changes (and when the first lines of a view come); lines that arrive later
  // (a pending one worked out) are added where the athlete is looking, so a pan or a zoom isn't thrown away.
  const fitted = useRef<string | null>(null)
  useEffect(() => {
    const map = mapRef.current
    if (map === null || !loaded) return undefined
    let current = true
    setState(NOT_DRAWN)
    const features = heatmapFeatures(data.lines, sport)
    const source = map.getSource(LAYER)
    if (source !== undefined && 'setData' in source) {
      (source as unknown as { setData: (value: typeof features) => void }).setData(features)
    }
    const drawnFor = `${data.year}:${sport ?? 'all'}`
    const { bounds } = firstView(data.lines, sport)
    if (bounds === null) {
      map.jumpTo({ center: [0, 20], zoom: 1 }) // nothing to draw: the world
      fitted.current = null
    } else if (fitted.current !== drawnFor) {
      map.fitBounds(bounds, FIT)
      fitted.current = drawnFor
    }
    const lines = new Set(features.features.map((feature) => feature.properties.workout_id)).size
    map.once('idle', () => {
      // A view that has changed meanwhile, or a map that has gone, says nothing.
      if (!current || mapRef.current !== map) return
      setState({ ready: true, drawnFor, lines, drawn: drawnSummary(map.queryRenderedFeatures({ layers: [LAYER] })) })
    })
    map.triggerRepaint()
    return () => { current = false }
  }, [data, sport, loaded])

  return (
    <div
      ref={container}
      role="region"
      aria-label="Map of where the workouts went"
      data-map={state.ready ? 'ready' : 'loading'}
      data-drawn-for={state.ready ? state.drawnFor : undefined}
      data-drawn={state.ready ? state.drawn : undefined}
      data-lines={state.ready ? state.lines : undefined}
      className="h-[28rem] w-full overflow-hidden rounded-lg ring-1 ring-zinc-950/10 sm:h-[36rem] dark:ring-white/10"
    />
  )
}
