// A workout's route on a map (step 7b): the training segments as a solid line, the stretches cut out of the
// training time (a car drive, a lift) dimmed (grey, dashed, see-through), the start and the finish marked,
// fitted to the route's box (widened to hold a car drive: route.ts). Loaded only through lazyPage (MapLibre is
// in its own chunk), only for a workout that has a line.
//
// When the map has drawn it says so on its container, from the map itself (what MapLibre rendered, not what it
// was given): data-map="ready", data-route-drawn and data-cut-drawn (how many rendered features each layer has
// in view), data-cut-opacity (the cut layer's line opacity). The browser check reads them.
import { NavigationControl, type Map as MapLibreMap } from 'maplibre-gl'
import { useEffect, useRef, useState } from 'react'
import type { WorkoutRoute } from '../api/workout'
import { routeBounds, routeLayers } from './route'
import { followSize, newMap } from './setup'

export const ROUTE_COLOUR = '#e11d48' // rose-600
export const CUT_COLOUR = '#71717a' // zinc-500
export const CUT_OPACITY = 0.6
const START_COLOUR = '#16a34a' // green-600
const FINISH_COLOUR = '#18181b' // zinc-900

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
}

export default function RouteMap({ route }: { route: WorkoutRoute }) {
  const container = useRef<HTMLDivElement>(null)
  const [state, setState] = useState<{ ready: boolean } & Drawn>({ ready: false, route: 0, cut: 0, cutOpacity: 1 })
  useEffect(() => {
    if (container.current === null || route.box === null) return undefined
    const bounds = routeBounds(route.box, route.segments)
    const map = newMap(container.current, { bounds, fitBoundsOptions: { padding: 40, maxZoom: 16 } })
    map.addControl(new NavigationControl({ showCompass: false }), 'top-right')
    map.on('load', () => {
      addRoute(map, route)
      map.once('idle', () => setState({ ready: true, ...drawn(map) }))
    })
    const stop = followSize(map, container.current)
    return () => {
      stop()
      map.remove()
    }
  }, [route])
  return (
    <div
      ref={container}
      role="region"
      aria-label="Map of the route"
      data-map={state.ready ? 'ready' : 'loading'}
      data-route-drawn={state.ready ? state.route : undefined}
      data-cut-drawn={state.ready ? state.cut : undefined}
      data-cut-opacity={state.ready ? state.cutOpacity : undefined}
      className="h-72 w-full overflow-hidden rounded-lg ring-1 ring-zinc-950/10 sm:h-96 dark:ring-white/10"
    />
  )
}
