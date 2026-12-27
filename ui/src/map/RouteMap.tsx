// A workout's route on a map (step 7b): the training segments as a solid line, the stretches cut out of the
// training time (a car drive, a lift) dimmed (grey, dashed, see-through), the start and the finish marked,
// fitted to the route's box (widened to hold a car drive: route.ts). Loaded only through lazyPage (MapLibre is
// in its own chunk), only for a workout that has a line.
//
// `hover` is a second of the workout (a chart's pointer): the map marks where the route was then (route.ts,
// `pointAt`), and the mark goes when it is null.
//
// When the map has drawn it says so on its container, from the map itself (what MapLibre rendered, not what it
// was given): data-map="ready", data-route-drawn and data-cut-drawn (how many rendered features each layer has
// in view), data-cut-opacity (the cut layer's line opacity), and for the hover mark data-hover ("on" when one is
// drawn, "off") with data-hover-at, where on the map's canvas it is drawn (pixels, never a place), and
// data-hover-on-line ("yes" when the route's line is drawn under it). The browser check reads them. A new route
// (another workout, a line made again) starts from "loading" again: nothing of the old map is said.
import { NavigationControl, type Map as MapLibreMap } from 'maplibre-gl'
import { useEffect, useRef, useState } from 'react'
import type { FeatureCollection, Point } from 'geojson'
import type { WorkoutRoute } from '../api/workout'
import { ROUTE_BOX } from './box'
import { pointAt, routeBounds, routeLayers } from './route'
import { followSize, newMap } from './setup'

export const ROUTE_COLOUR = '#e11d48' // rose-600
export const CUT_COLOUR = '#71717a' // zinc-500
export const CUT_OPACITY = 0.6
const START_COLOUR = '#16a34a' // green-600
const FINISH_COLOUR = '#18181b' // zinc-900
const HOVER_COLOUR = '#2563eb' // blue-600
const NOTHING: FeatureCollection<Point> = { type: 'FeatureCollection', features: [] }

type Drawn = { route: number; cut: number; cutOpacity: number }

function drawn(map: MapLibreMap): Drawn {
  const opacity = map.getPaintProperty('route-cut', 'line-opacity')
  return {
    route: map.queryRenderedFeatures({ layers: ['route-training'] }).length,
    cut: map.queryRenderedFeatures({ layers: ['route-cut'] }).length,
    cutOpacity: typeof opacity === 'number' ? opacity : 1,
  }
}

function addRoute(map: MapLibreMap, route: WorkoutRoute): void {
  const layers = routeLayers(route.segments)
  map.addSource('route-cut', { type: 'geojson', data: layers.cut })
  map.addSource('route-training', { type: 'geojson', data: layers.training })
  map.addSource('route-ends', { type: 'geojson', data: layers.ends })
  map.addLayer({
    id: 'route-cut', type: 'line', source: 'route-cut',
    layout: { 'line-cap': 'round', 'line-join': 'round' },
    paint: { 'line-color': CUT_COLOUR, 'line-width': 3, 'line-opacity': CUT_OPACITY, 'line-dasharray': [1.5, 1.5] },
  })
  map.addLayer({
    id: 'route-training', type: 'line', source: 'route-training',
    layout: { 'line-cap': 'round', 'line-join': 'round' },
    paint: { 'line-color': ROUTE_COLOUR, 'line-width': 4 },
  })
  map.addLayer({
    id: 'route-ends', type: 'circle', source: 'route-ends',
    paint: {
      'circle-radius': 6,
      'circle-color': ['match', ['get', 'end'], 'start', START_COLOUR, FINISH_COLOUR],
      'circle-stroke-color': '#ffffff',
      'circle-stroke-width': 2,
    },
  })
  map.addSource('route-hover', { type: 'geojson', data: NOTHING })
  map.addLayer({
    id: 'route-hover', type: 'circle', source: 'route-hover',
    paint: { 'circle-radius': 7, 'circle-color': HOVER_COLOUR, 'circle-stroke-color': '#ffffff', 'circle-stroke-width': 3 },
  })
}

// How near the drawn line the hover mark must be to count as on it (pixels: the line's width and a little).
const ON_LINE_PX = 4
const NOT_DRAWN: { ready: boolean } & Drawn = { ready: false, route: 0, cut: 0, cutOpacity: 1 }

type HoverDrawn = { at: string; onLine: boolean }

/** The hover mark as drawn: off, or where on the canvas (pixels), and whether the route's line is drawn under it
 * (MapLibre's rendered features within a few pixels: the mark is on the route, not just somewhere). */
function hoverDrawn(map: MapLibreMap): HoverDrawn | null {
  const found = map.queryRenderedFeatures({ layers: ['route-hover'] })[0]
  if (found === undefined || found.geometry.type !== 'Point') return null
  const at = map.project(found.geometry.coordinates as [number, number])
  const near = map.queryRenderedFeatures(
    [[at.x - ON_LINE_PX, at.y - ON_LINE_PX], [at.x + ON_LINE_PX, at.y + ON_LINE_PX]],
    { layers: ['route-training', 'route-cut'] })
  return { at: `${Math.round(at.x)},${Math.round(at.y)}`, onLine: near.length > 0 }
}

export default function RouteMap({ route, hover = null }: { route: WorkoutRoute; hover?: number | null }) {
  const container = useRef<HTMLDivElement>(null)
  const mapRef = useRef<MapLibreMap | null>(null)
  const [state, setState] = useState<{ ready: boolean } & Drawn>(NOT_DRAWN)
  const [hoverAt, setHoverAt] = useState<HoverDrawn | null>(null)
  useEffect(() => {
    if (container.current === null || route.box === null) return undefined
    const bounds = routeBounds(route.box, route.segments)
    const map = newMap(container.current, { bounds, fitBoundsOptions: { padding: 40, maxZoom: 16 } })
    // The north arrow under the zoom buttons (heatmap round 2): it turns with the map, and a click on it turns the
    // map back to north.
    map.addControl(new NavigationControl({ showCompass: true }), 'top-right')
    map.on('load', () => {
      addRoute(map, route)
      map.once('idle', () => {
        mapRef.current = map
        setState({ ready: true, ...drawn(map) })
      })
    })
    const stop = followSize(map, container.current)
    return () => {
      mapRef.current = null
      stop()
      map.remove()
      // Nothing of this map is said once it is gone: the next route's map says what it drew.
      setState(NOT_DRAWN)
      setHoverAt(null)
    }
  }, [route])
  // The hover mark: moved to where the route was at that second, or taken away.
  useEffect(() => {
    const map = mapRef.current
    if (map === null || !state.ready) return
    const at = hover === null ? null : pointAt(route.segments, hover)
    const source = map.getSource('route-hover')
    if (source === undefined || !('setData' in source)) return
    ;(source as { setData: (data: FeatureCollection<Point>) => void }).setData(at === null ? NOTHING : {
      type: 'FeatureCollection',
      features: [{ type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates: at } }],
    })
    map.once('idle', () => {
      if (mapRef.current === map) setHoverAt(hoverDrawn(map)) // not a map that has gone meanwhile
    })
    map.triggerRepaint()
  }, [hover, route, state.ready])
  return (
    <div
      ref={container}
      role="region"
      aria-label="Map of the route"
      data-map={state.ready ? 'ready' : 'loading'}
      data-route-drawn={state.ready ? state.route : undefined}
      data-cut-drawn={state.ready ? state.cut : undefined}
      data-cut-opacity={state.ready ? state.cutOpacity : undefined}
      data-hover={hoverAt === null ? 'off' : 'on'}
      data-hover-at={hoverAt?.at}
      data-hover-on-line={hoverAt === null ? undefined : hoverAt.onLine ? 'yes' : 'no'}
      className={`${ROUTE_BOX} overflow-hidden ring-1 ring-zinc-950/10 dark:ring-white/10`}
    />
  )
}
