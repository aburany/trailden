// The heatmap (step 7c, phase C): `GET /api/v1/heatmap` (one year's light lines of the outdoor workouts, or every
// year's: their training segments, never a cut one, never an indoor workout). Typed from the contract (openapi.ts).
//
// The answer holds positions (where the athlete trains): it goes to the map and nowhere else. The page asks for
// the whole world (no box: no position ever goes into an address, not even an API call's) and a year, or no year
// for every year (heatmap round 2); the sport is chosen on the page, among the lines. The page's own address says
// the year (`all` for every year), the sport and what is shown (`/heatmap?year=2026&sport=run&show=explored`; the
// explored squares are api/explored.ts's), never a place or a view of the map. The detailed lines of a zoomed-in view are another call (`POST heatmap/detail`, below), its box in the body.
//
// While some workout's line of the year is `pending` (a recompute of the athlete waits or runs) the page asks
// again every half minute, as a poll (a background call: an unreachable server never reloads the page for it);
// `missing` (nothing will make it before the next update) is never asked again. Half a minute, not the 5 s of a
// small answer (review of 7c, S4): a year is a few hundred kilobytes, and a first recompute with route lines takes
// minutes. The line still comes as soon as it is made: a pending heatmap makes the frame's freshness answer
// pending too, which the frame asks every 5 s, and when that clears every page's data is asked again
// (api/freshness.ts).
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import type { Box } from '../map/heatmap'
import { SPORTS, type Sport } from '../sport'
import { request, type RequestOptions } from './client'
import { BIG, POLL_STALLED_MS, ask } from './freshness'
import type { components } from './openapi'

export type Heatmap = components['schemas']['Heatmap']
export type HeatmapLine = components['schemas']['HeatmapLine']
export type HeatmapDetail = components['schemas']['HeatmapDetail']

export const HEATMAP = 'heatmap'
export const HEATMAP_DETAIL = 'heatmap-detail'
export const HEATMAP_POLL_MS = POLL_STALLED_MS // while a line of the year is pending: the stalled pace, always
export const HEATMAP_ALL_POLL_MS = 300_000 // the same for all years: every line there is, each time
export const YEAR_MIN = 1900 // the years the server takes (api/heatmap.py)
export const YEAR_MAX = 9998
export const ALL_YEARS = 'all' // "All years" in the page's address (heatmap round 2): the server is asked for no year

function isSport(text: string): text is Sport {
  return Object.hasOwn(SPORTS, text)
}

/** A year the page shows: one year, or every year. */
export type HeatmapYear = number | typeof ALL_YEARS
/** What the map shows: the lines, or the squares he has been in. */
export type HeatmapShow = 'lines' | 'explored'
export type HeatmapView = { year: HeatmapYear | null; sport: Sport | null; show: HeatmapShow }

/** The view the address asks for: a year the server takes, or every year (`all`; else none: the page's default),
 * a sport the sport module names (else all), and the lines unless it says `explored`. Nothing else is read from the
 * address. */
export function viewOf(params: URLSearchParams): HeatmapView {
  const year = params.get('year')
  const sport = params.get('sport')
  const asYear = year !== null && /^[0-9]{4}$/.test(year) ? Number(year) : null
  return {
    year: year === ALL_YEARS ? ALL_YEARS : asYear !== null && asYear >= YEAR_MIN && asYear <= YEAR_MAX ? asYear : null,
    sport: sport !== null && isSport(sport) ? sport : null,
    show: params.get('show') === 'explored' ? 'explored' : 'lines',
  }
}

/** The page's address for a view (absolute; a year or a sport that is null, and the lines, are left out). */
export function heatmapHref(view: HeatmapView): string {
  const query = new URLSearchParams()
  if (view.year !== null) query.set('year', String(view.year))
  if (view.sport !== null) query.set('sport', view.sport)
  if (view.show !== 'lines') query.set('show', view.show)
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

/** The year the page opens on when its address names none: that of the last workout with a line on the map (after New
 * Year the last workout is often an indoor one, and the map was empty), else the last workout's. */
export function startYear(lastLine: string | null, last: string | null): number | null {
  const day = lastLine ?? last
  return day === null ? null : Number(day.slice(0, 4))
}

/** The call for a year, or for every year: no year at all. */
export function heatmapCall(year: HeatmapYear): string {
  return year === ALL_YEARS ? '/api/v1/heatmap' : `/api/v1/heatmap?${new URLSearchParams({ year: String(year) })}`
}

/** How often to ask again: only while a line is pending, a year every half minute, all years (every line there is)
 * every five minutes; never otherwise (`missing` too). When nothing is pending any more the frame asks at once. */
export function heatmapPollInterval(found: Heatmap | undefined, year: HeatmapYear | null): number | false {
  if (found?.pending !== true) return false
  return year === ALL_YEARS ? HEATMAP_ALL_POLL_MS : HEATMAP_POLL_MS
}

export function heatmapQuery(year: HeatmapYear | null) {
  return {
    queryKey: [HEATMAP, year], queryFn: ask<Heatmap>(heatmapCall(year ?? ALL_YEARS)),
    meta: { [BIG]: year === ALL_YEARS },
  }
}

/** The lines of `year`; null: nothing is asked (no year known yet, or the page shows the squares). */
export function useHeatmap(year: HeatmapYear | null) {
  return useQuery({
    ...heatmapQuery(year),
    enabled: year !== null,
    placeholderData: keepPreviousData,
    refetchInterval: (query: { state: { data: Heatmap | undefined } }) =>
      heatmapPollInterval(query.state.data, year),
  })
}

// --- heatmap round 2: the detailed lines of a zoomed-in view -------------------------------------------------------
//
// `POST /api/v1/heatmap/detail`: the stored 3 m lines of the workouts that pass through the view's box, clipped to
// it grown by a margin (the answer's `box`), capped (newest kept). **The box goes in the body**, never in a URL: an
// address, a query string or anything the browser keeps can be logged or read later. The query's key holds the box
// in memory only (TanStack's cache; nothing is persisted), and the answer is dropped as soon as nothing shows it
// (`gcTime` 0): a pan must not pile up answers. A call the map no longer needs is cancelled (TanStack aborts it when
// its key changes; the fetch wrapper passes the abort through, never as an unreachable server). A background call:
// a failure never reloads the page; the light lines stay.

/** What the page asks the detailed lines for: a year (or every year), a sport (or every sport) and the box. */
export type DetailAsk = { year: HeatmapYear; sport: Sport | null; box: Box }

/** The call's body: the box, the year (null: every year) and the sport (null: every sport). */
export function detailBody(ask: DetailAsk): { south: number; west: number; north: number; east: number; year: number | null; sport: Sport | null } {
  const { south, west, north, east } = ask.box
  return { south, west, north, east, year: ask.year === ALL_YEARS ? null : ask.year, sport: ask.sport }
}

export function fetchHeatmapDetail(ask: DetailAsk, options: RequestOptions = {}): Promise<HeatmapDetail> {
  return request<HeatmapDetail>('POST', '/api/v1/heatmap/detail', detailBody(ask), options)
}

/** Whether `found` answers the year and the sport shown (an answer of another one is never drawn). */
export function detailIsFor(found: HeatmapDetail | undefined, year: HeatmapYear, sport: Sport | null): found is HeatmapDetail {
  return found !== undefined && (found.year ?? ALL_YEARS) === year && found.sport === sport
}

export function useHeatmapDetail(ask: DetailAsk | null) {
  const box = ask === null ? null : [ask.box.south, ask.box.west, ask.box.north, ask.box.east]
  return useQuery({
    queryKey: [HEATMAP_DETAIL, ask?.year ?? null, ask?.sport ?? null, box],
    queryFn: ({ signal }) => fetchHeatmapDetail(ask as DetailAsk, { signal, background: true }),
    enabled: ask !== null,
    gcTime: 0,
    retry: false,
    // While the next box is asked, the last answer of the same year and sport stays drawn where it covers.
    placeholderData: (previous) => (ask !== null && detailIsFor(previous, ask.year, ask.sport) ? previous : undefined),
  })
}
