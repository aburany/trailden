// MapLibre with OpenFreeMap's Liberty style (copied into the repo, so the repo fixes which hosts the map asks:
// tiles.openfreemap.org only; the sources stay remote, their tile version changes weekly).
// The worker is our own file (`setWorkerUrl` with Vite's `?url`, FACTS.md): started as a module worker from
// this site, so the policy needs `worker-src 'self'` and no `blob:`. It runs under the policy of its own answer,
// the app policy (headers.py), which lets it fetch the tiles.
import type { Feature, LineString } from 'geojson'
import { Map as MapLibreMap, setWorkerUrl, type StyleSpecification } from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?url'
import { useEffect, useRef, useState } from 'react'
import liberty from './liberty.json'

setWorkerUrl(workerUrl)

// A made-up loop on Margaret Island, Budapest.
const LINE: Feature<LineString> = {
  type: 'Feature',
  properties: {},
  geometry: {
    type: 'LineString',
    coordinates: [
      [19.0466, 47.5175], [19.0498, 47.5233], [19.0521, 47.5291], [19.0534, 47.5340],
      [19.0510, 47.5352], [19.0479, 47.5301], [19.0452, 47.5240], [19.0441, 47.5190], [19.0466, 47.5175],
    ],
  },
}

export default function MapProbe() {
  const container = useRef<HTMLDivElement>(null)
  const [state, setState] = useState('loading')
  useEffect(() => {
    if (container.current === null) return
    const map = new MapLibreMap({
      container: container.current,
      style: liberty as unknown as StyleSpecification,
      bounds: [19.040, 47.516, 19.056, 47.536],
      fitBoundsOptions: { padding: 32 },
      attributionControl: { compact: true },
    })
    map.on('load', () => {
      map.addSource('route', { type: 'geojson', data: LINE })
      map.addLayer({ id: 'route', type: 'line', source: 'route', paint: { 'line-color': '#e11d48', 'line-width': 4 } })
      map.once('idle', () => setState('ready'))
    })
    // MapLibre measures its container when it starts and on window resizes only: follow the container too.
    const sized = new ResizeObserver(() => map.resize())
    sized.observe(container.current)
    return () => {
      sized.disconnect()
      map.remove()
    }
  }, [])
  return <div ref={container} data-probe-map={state} className="mt-4 h-96 w-full overflow-hidden rounded-lg" />
}
