// The heatmap (step 7c, phase C): `GET /api/v1/heatmap` (one year's light lines of the outdoor workouts: their
// training segments, never a cut one, never an indoor workout). Typed from the contract (openapi.ts).
//
// The answer holds positions (where the athlete trains): it goes to the map and nowhere else. The page asks for
// the whole world (no box: no position ever goes into an address, not even an API call's) and a year; the sport
// is chosen on the page, among the year's lines. The page's own address says the year and the sport
// (`/heatmap?year=2026&sport=run`), never a place or a view of the map.
//
// While some workout's line of the year is `pending` (a recompute of the athlete waits or runs) the page asks
// again every half minute, as a poll (a background call: an unreachable server never reloads the page for it);
// `missing` (nothing will make it before the next update) is never asked again. Half a minute, not the 5 s of a
// small answer (review of 7c, S4): a year is a few hundred kilobytes, and a first recompute with route lines takes
// minutes. The line still comes as soon as it is made: a pending heatmap makes the frame's freshness answer
// pending too, which the frame asks every 5 s, and when that clears every page's data is asked again
// (api/freshness.ts).
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { SPORTS, type Sport } from '../sport'
import { request, type RequestOptions } from './client'
import { POLL_STALLED_MS, asPoll } from './freshness'
import type { components } from './openapi'

export type Heatmap = components['schemas']['Heatmap']
export type HeatmapLine = components['schemas']['HeatmapLine']

export const HEATMAP = 'heatmap'
export const HEATMAP_POLL_MS = POLL_STALLED_MS // while a line of the year is pending: the stalled pace, always
export const YEAR_MIN = 1900 // the years the server takes (api/heatmap.py)
export const YEAR_MAX = 9998

function isSport(text: string): text is Sport {
  return Object.hasOwn(SPORTS, text)
}

export type HeatmapView = { year: number | null; sport: Sport | null }

/** The view the address asks for: a year the server takes (else none: the page's default) and a sport the sport
 * module names (else all). Nothing else is read from the address. */
export function viewOf(params: URLSearchParams): HeatmapView {
  const year = params.get('year')
  const sport = params.get('sport')
  const asYear = year !== null && /^[0-9]{4}$/.test(year) ? Number(year) : null
  return {
    year: asYear !== null && asYear >= YEAR_MIN && asYear <= YEAR_MAX ? asYear : null,
    sport: sport !== null && isSport(sport) ? sport : null,
  }
}

/** The page's address for a year and a sport (absolute; none of them left out when null). */
export function heatmapHref(view: HeatmapView): string {
  const query = new URLSearchParams()
  if (view.year !== null) query.set('year', String(view.year))
  if (view.sport !== null) query.set('sport', view.sport)
  const text = query.toString()
  return text === '' ? '/heatmap' : `/heatmap?${text}`
}

/** The years the athlete has workouts in, newest first: from the first workout's to the last one's (the server's
 * days: the year is their first four digits). */
export function yearsOf(first: string | null, last: string | null): number[] {
  if (first === null || last === null) return []
  const from = Number(first.slice(0, 4))
  const to = Number(last.slice(0, 4))
  const years = []
  for (let year = to; year >= from && years.length < YEAR_MAX - YEAR_MIN + 1; year -= 1) years.push(year)
  return years
}

export function fetchHeatmap(year: number, options: RequestOptions = {}): Promise<Heatmap> {
  return request<Heatmap>('GET', `/api/v1/heatmap?${new URLSearchParams({ year: String(year) })}`, undefined, options)
}

/** How often to ask again: only while a line of the year is pending, every half minute; never otherwise
 * (`missing` too). */
export function heatmapPollInterval(found: Heatmap | undefined): number | false {
  return found?.pending === true ? HEATMAP_POLL_MS : false
}

export function useHeatmap(year: number | null) {
  return useQuery({
    queryKey: [HEATMAP, year],
    queryFn: ({ client, queryKey }) => fetchHeatmap(year as number, asPoll(client, queryKey)),
    enabled: year !== null,
    placeholderData: keepPreviousData,
    refetchInterval: (query: { state: { data: Heatmap | undefined } }) => heatmapPollInterval(query.state.data),
  })
}
