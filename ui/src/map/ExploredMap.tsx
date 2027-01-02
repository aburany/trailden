// The explored squares on the map (the heatmap page's "Explored"): every square he was in in the year shown (or ever,
// by the sport shown), all in one light violet: new or not, and however often. The paper map stays as it is, and the
// squares lie under its names. They are shapes drawn on our side from what the server sent: nothing more is asked of
// the map's server, and no square or view of the map ever goes into an address (MapLibre's `hash` stays off).
//
// A click or a tap picks a square: a line round it, and a few words in the map's corner (who was there first and last,
// how many passed), from the answer already held. **By keyboard:** the map takes the focus (Tab), the arrow keys move
// it, a cross marks its middle, and Enter picks the square there; the words are read out (`role="status"`), and their
// links follow the map in the tab order. Escape, or the button, closes them. Another year or sport closes them too.
//
// The first view is where most of it is (map/squares.ts, firstSquares); squares that come later are added where he is
// looking. Loaded only through lazyPage: MapLibre's chunk (map/setup.ts).
//
// When the map has drawn it says so on its container (the browser check reads it): data-map="ready", data-drawn-for (the
// year and the sport), data-squares (how many squares it drew), data-zoom, and data-picked (how many workouts passed the
// square picked, and how many of them in the year: "12/4"; "0/0" for one he wasn't in). Counts only, never a place.
import { NavigationControl, type GeoJSONSource, type Map as MapLibreMap, type MapMouseEvent } from 'maplibre-gl'
import { XMarkIcon } from '@heroicons/react/20/solid'
import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { ALL_YEARS } from '../api/heatmap'
import type { Explored } from '../api/explored'
import { TextLink } from '../catalyst/text'
import { notVisitedText, passedText, soFar, sportText, visitText } from '../explored'
import { formatDay } from '../format/units'
import { HEATMAP_BOX } from './box'
import { firstName, followSize, newMap } from './setup'
import { firstSquares, indexOf, keyOf, squareAt, squareShapes } from './squares'

const SQUARES = 'explored-squares'
const PICKED = 'explored-picked'
const COLOUR = '#7c3aed' // violet-600: not a colour of the paper map, nor of the heatmap's lines
// Room on the right for the zoom buttons (top right).
const FIT = { padding: { top: 40, bottom: 40, left: 40, right: 56 }, maxZoom: 12, animate: false } as const

type Square = { column: number; row: number }

/** Puts `shapes` on the map as the source `id`; its layers once, under the map's names. */
function lay(map: MapLibreMap, id: string, shapes: ReturnType<typeof squareShapes>, fill: number): void {
  const source = map.getSource(id)
  if (source !== undefined) {
    (source as GeoJSONSource).setData(shapes)
    return
  }
  const names = firstName(map)
  // No simplifying: a square that is a dot from far out stays one instead of being left out.
  map.addSource(id, { type: 'geojson', data: shapes, tolerance: 0 })
  map.addLayer({ id, type: 'fill', source: id, paint: { 'fill-color': COLOUR, 'fill-opacity': fill, 'fill-antialias': false } }, names)
  map.addLayer({
    id: `${id}-edge`, type: 'line', source: id,
    paint: id === PICKED ? { 'line-color': '#4c1d95', 'line-width': 2.5 } : {
      'line-color': COLOUR,
      'line-width': ['interpolate', ['linear'], ['zoom'], 8, 0.5, 14, 1.5],
      // From far out a square is a few pixels: edges would be all there is.
      'line-opacity': ['interpolate', ['linear'], ['zoom'], 8, 0, 10, 0.45],
    },
  }, names)
}

/** What there is to say of the square picked. */
function Words({ data, at, close }: { data: Explored; at: number | undefined; close: () => void }) {
  const day = (i: number) => {
    const visit = data.visits[i]
    return <TextLink href={`/workouts/${visit.workout_id}`} className="whitespace-nowrap">{formatDay(visit.day)}</TextLink>
  }
  const { first, newest, workouts, in_year } = data.squares
  const sport = sportText(data.sport)
  const open = soFar(data)
  return (
    <div className="absolute top-3 left-3 z-10 flex max-w-[calc(100%-4.5rem)] items-start gap-x-3 rounded-lg bg-white px-4 py-3 text-sm/6 text-zinc-700 shadow-lg ring-1 ring-zinc-950/10 sm:max-w-sm dark:bg-zinc-800 dark:text-zinc-300 dark:ring-white/10"
      data-square={at === undefined ? 'none' : 'visited'}>
      <div>
        {sport !== null && <p className="font-medium text-zinc-950 dark:text-white" data-square-sport="">{sport}</p>}
        {at === undefined ? <p>{notVisitedText(data)}</p> : (
          <>
            <p>{visitText('First', open)} {day(first[at])}</p>
            {newest[at] !== first[at] && <p>{visitText('Newest', open)} {day(newest[at])}</p>}
            <p>{passedText({ workouts: workouts[at], inYear: in_year[at], year: data.year, soFar: open })}</p>
          </>
        )}
      </div>
      <button type="button" onClick={close} data-square-close="" aria-label="Close"
        className="-m-2 flex-none rounded-lg p-2 text-zinc-500 hover:text-zinc-950 focus-visible:outline-2 focus-visible:outline-blue-500 dark:text-zinc-400 dark:hover:text-white">
        <XMarkIcon aria-hidden="true" className="size-5" />
      </button>
    </div>
  )
}

export default function ExploredMap({ data }: { data: Explored }) {
  const container = useRef<HTMLDivElement>(null)
  const mapRef = useRef<MapLibreMap | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [drawn, setDrawn] = useState<{ drawnFor: string; squares: number } | null>(null)
  const [zoom, setZoom] = useState<string>()
  const [keys, setKeys] = useState(false) // the map has the focus, by the keyboard
  const [noMap, setNoMap] = useState(false)
  const [lost, setLost] = useState(false) // the graphics context is gone (for now)
  const hint = useId()
  const shownFor = `${data.year ?? ALL_YEARS}:${data.sport ?? 'all'}`
  // The square picked, for the year and the sport it was picked in: with another one it is none.
  const [pick, setPick] = useState<{ square: Square; shownFor: string } | null>(null)
  const picked = pick !== null && pick.shownFor === shownFor ? pick.square : null
  const places = useMemo(() => indexOf(data.squares), [data.squares])
  const at = picked === null ? undefined : places.get(keyOf(picked.column, picked.row))

  const latest = useRef({ pickAt: (_lon: number, _lat: number) => {} })
  latest.current = {
    pickAt: (lon, lat) => {
      const square = squareAt(lon, lat)
      setPick(square === null ? null : { square, shownFor })
    },
  }
  const close = () => {
    setPick(null)
    mapRef.current?.getCanvas().focus()
  }

  // The map itself, once: the world until the squares come.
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
    map.addControl(new NavigationControl({ showCompass: true }), 'top-right')
    const canvas = map.getCanvas()
    canvas.setAttribute('aria-describedby', hint)
    const focused = () => setKeys(canvas.matches(':focus-visible'))
    const left = () => setKeys(false)
    const pressed = (event: KeyboardEvent) => {
      if (event.key === 'Enter') {
        const { lng, lat } = map.getCenter()
        latest.current.pickAt(lng, lat)
      } else if (event.key === 'Escape') {
        setPick(null)
      }
    }
    canvas.addEventListener('focus', focused)
    canvas.addEventListener('blur', left)
    canvas.addEventListener('keydown', pressed)
    map.on('click', (event: MapMouseEvent) => latest.current.pickAt(event.lngLat.lng, event.lngLat.lat))
    map.on('zoomend', () => setZoom(map.getZoom().toFixed(1)))
    map.on('load', () => {
      mapRef.current = map
      setLoaded(true)
    })
    // The browser took the graphics card away: MapLibre builds its map again when it is back.
    map.on('webglcontextlost', () => setLost(true))
    map.on('style.load', () => setLost(false))
    const stop = followSize(map, element)
    return () => {
      mapRef.current = null
      stop()
      map.remove()
    }
  }, [hint])

  // The fit: when the year or the sport changes, and when the first squares come.
  const fitted = useRef<string | null>(null)
  useEffect(() => {
    const map = mapRef.current
    if (map === null || !loaded) return
    const { bounds } = firstSquares(data.squares)
    if (bounds === null) {
      map.jumpTo({ center: [0, 20], zoom: 1 })
      fitted.current = null
    } else if (fitted.current !== shownFor) {
      map.resize() // the words over the map may have grown or gone by a line with this very view
      map.fitBounds(bounds, FIT)
      fitted.current = shownFor
    }
  }, [data.squares, shownFor, loaded])

  useEffect(() => {
    const map = mapRef.current
    if (map === null || !loaded) return undefined
    setDrawn(null)
    if (lost) return undefined
    let current = true
    const { column, row } = data.squares
    lay(map, SQUARES, squareShapes(column, row), 0.35)
    void map.once('idle', () => {
      if (current && mapRef.current === map) setDrawn({ drawnFor: shownFor, squares: column.length })
    })
    map.triggerRepaint()
    return () => { current = false }
  }, [data.squares, shownFor, loaded, lost])

  const [column, row] = [picked?.column, picked?.row]
  useEffect(() => {
    const map = mapRef.current
    if (map === null || !loaded || lost) return
    lay(map, PICKED, column === undefined || row === undefined ? squareShapes([], []) : squareShapes([column], [row]), 0.2)
  }, [column, row, loaded, lost])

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
      <div className="relative flex grow flex-col">
        <div
          ref={container}
          role="region"
          aria-label="Map of the squares you have been in"
          data-map={drawn !== null ? 'ready' : 'loading'}
          data-drawn-for={drawn?.drawnFor}
          data-squares={drawn?.squares}
          data-zoom={zoom}
          data-picked={picked === null ? '' : at === undefined ? '0/0' : `${data.squares.workouts[at]}/${data.squares.in_year[at]}`}
          className={`${HEATMAP_BOX} overflow-hidden ring-1 ring-zinc-950/10 dark:ring-white/10`}
        />
        {keys && (
          <div aria-hidden="true" data-map-cross="" className="pointer-events-none absolute top-1/2 left-1/2 size-6 -translate-1/2">
            <div className="absolute inset-y-0 left-1/2 w-0.5 -translate-x-1/2 bg-zinc-950" />
            <div className="absolute inset-x-0 top-1/2 h-0.5 -translate-y-1/2 bg-zinc-950" />
          </div>
        )}
        <div role="status">
          {picked !== null && <Words data={data} at={at} close={close} />}
        </div>
        <p id={hint} data-map-keys="" className={keys
          ? 'pointer-events-none absolute bottom-3 left-3 z-10 max-w-[calc(100%-4.5rem)] rounded-lg bg-white px-3 py-2 text-sm/6 text-zinc-700 shadow-lg ring-1 ring-zinc-950/10 dark:bg-zinc-800 dark:text-zinc-300 dark:ring-white/10'
          : 'sr-only'}>
          The arrow keys move the map. Enter picks the square in the middle.
        </p>
      </div>
      {lost && (
        <p className={note} data-heatmap-state="map-lost">
          The browser has stopped drawing the map. It comes back by itself as a rule; if it doesn&apos;t, load the page
          again.
        </p>
      )}
    </>
  )
}
