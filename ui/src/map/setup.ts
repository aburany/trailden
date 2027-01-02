// The one map setup of the app (step 7b; 7c's heatmap uses it too). Every map is made here, so nothing about
// MapLibre is decided per page:
// - **the worker** is our own file (`setWorkerUrl` with Vite's `?url` import), set once, when this module first
//   loads: MapLibre starts it as a module worker from this site, so the content policy needs `worker-src 'self'`
//   and no `blob:`. It runs under the policy of its own answer: the app policy (the server sends it on every
//   file under /assets/), which lets it fetch the tiles (ui/README.md, "The content policy");
// - **the style** is OpenFreeMap's Liberty, copied into the repo (`liberty.json`), so the repo fixes the hosts a
//   map asks: tiles.openfreemap.org only, the one outside host (Ákos, 7 Dec). Its sources stay remote: the
//   tile version changes weekly.
// This module is loaded only by a page part that draws a map (through lazyPage): the entry chunk never holds
// MapLibre (a Python test reads the build).
import { Map as MapLibreMap, setWorkerUrl, type MapOptions, type StyleSpecification } from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?url'
import liberty from './liberty.json'

setWorkerUrl(workerUrl)

export const STYLE = liberty as unknown as StyleSpecification

/** A map in `container` with the app's style. No full-screen button (the permissions policy has none). */
export function newMap(container: HTMLElement, options: Omit<MapOptions, 'container' | 'style'> = {}): MapLibreMap {
  return new MapLibreMap({
    container,
    style: STYLE,
    attributionControl: { compact: true },
    // A page scrolls past the map: zoom with Ctrl and the wheel, pan with two fingers on a phone.
    cooperativeGestures: true,
    ...options,
  })
}

/** MapLibre measures its container when it starts and on window resizes only: follow the container too. Returns
 * what stops it. */
export function followSize(map: MapLibreMap, container: HTMLElement): () => void {
  const sized = new ResizeObserver(() => map.resize())
  sized.observe(container)
  return () => sized.disconnect()
}

/** The lowest of the map's names: what a page lays over the map goes under it, so the names stay readable. (The names
 * are the symbols on top of everything else; an earlier one, the one-way arrows, lies among the roads.) */
export function firstName(map: MapLibreMap): string | undefined {
  const layers = map.getStyle().layers
  let first = layers.length
  while (first > 0 && layers[first - 1].type === 'symbol') first -= 1
  return layers[first]?.id
}
