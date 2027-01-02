// The explored squares (the heatmap page's "Explored"): `GET /api/v1/explored` (the squares of the web map the outdoor
// workouts of a year were in, or of every year, by one sport or all; how many were new; the largest block; and of
// each square who was there first and last). Typed from the contract (openapi.ts).
//
// The squares say where he trains: they go to the map and nowhere else. The address of the call says a year and a
// sport, never a place, and a tap on a square asks the server for nothing.
//
// While some workouts' squares are being worked out (`pending`) the page asks again by itself, at the heatmap's pace:
// a background call. They also come with the frame's own asking, as soon as the job is done (api/freshness.ts).
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import type { Sport } from '../sport'
import { BIG, ask } from './freshness'
import { ALL_YEARS, HEATMAP_ALL_POLL_MS, HEATMAP_POLL_MS, type HeatmapYear } from './heatmap'
import type { components } from './openapi'

export type Explored = components['schemas']['Explored']

export const EXPLORED = 'explored'

/** The call for a year, or for every year (no year at all), by a sport or by all. */
export function exploredCall(year: HeatmapYear, sport: Sport | null): string {
  const query = new URLSearchParams()
  if (year !== ALL_YEARS) query.set('year', String(year))
  if (sport !== null) query.set('sport', sport)
  const text = query.toString()
  return text === '' ? '/api/v1/explored' : `/api/v1/explored?${text}`
}

export function exploredPollInterval(found: Explored | undefined): number | false {
  if (found?.pending !== true) return false
  return found.year === null ? HEATMAP_ALL_POLL_MS : HEATMAP_POLL_MS
}

export function exploredQuery(year: HeatmapYear | null, sport: Sport | null) {
  return {
    queryKey: [EXPLORED, year, sport], queryFn: ask<Explored>(exploredCall(year ?? ALL_YEARS, sport)),
    meta: { [BIG]: year === ALL_YEARS },
  }
}

/** The squares of `year` by `sport`; a null year: nothing is asked (none known yet, or the page shows the lines). */
export function useExplored(year: HeatmapYear | null, sport: Sport | null) {
  return useQuery({
    ...exploredQuery(year, sport),
    enabled: year !== null,
    placeholderData: keepPreviousData,
    refetchInterval: (query: { state: { data: Explored | undefined } }) => exploredPollInterval(query.state.data),
  })
}
