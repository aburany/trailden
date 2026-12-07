// One workout's page (step 7b): `GET /api/v1/workouts/<id>` (the workout, its edit, what its file said, its
// records at the time, whether its rows are out of date), `.../route` (the line for its map) and `.../chart` (its
// thinned streams, for the charts of phase B). Typed from the contract (openapi.ts).
//
// The route answer holds positions (where the athlete trains): it goes to the map and nowhere else (never a log,
// never the address). While it is pending (the worker hasn't made the line yet: after an update every workout
// waits for minutes) the page asks for it again every few seconds, so the map appears by itself.
import { useQuery } from '@tanstack/react-query'
import { request } from './client'
import type { components } from './openapi'

export type WorkoutDetail = components['schemas']['WorkoutDetail']
export type RecordBadge = components['schemas']['RecordBadge']
export type WorkoutRoute = components['schemas']['WorkoutRoute']
export type RouteSegment = components['schemas']['RouteSegment']
export type RouteBox = components['schemas']['RouteBox']
export type WorkoutChart = components['schemas']['WorkoutChart']

export const WORKOUT = 'workout'
export const WORKOUT_ROUTE = 'workout-route'
export const WORKOUT_CHART = 'workout-chart'
export const ROUTE_POLL_MS = 5_000 // while the route is pending
// The largest id the API takes (a bigint); a page address with anything else asks nothing (`workoutId`).
const ID_SHAPE = /^[1-9][0-9]{0,17}$/

/** The workout's id from the page's address: a whole number from 1, else null (no call is made for it). */
export function workoutId(text: string | undefined): number | null {
  if (text === undefined || !ID_SHAPE.test(text)) return null
  const id = Number(text)
  return Number.isSafeInteger(id) ? id : null
}

export function fetchWorkout(id: number): Promise<WorkoutDetail> {
  return request<WorkoutDetail>('GET', `/api/v1/workouts/${id}`)
}

export function fetchWorkoutRoute(id: number): Promise<WorkoutRoute> {
  return request<WorkoutRoute>('GET', `/api/v1/workouts/${id}/route`)
}

/** The streams thinned to at most `maxPoints` buckets (the server caps it at 2000), of the window from `firstS` up
 * to, not including, `lastS` (the end when null). */
export function fetchWorkoutChart(id: number, maxPoints: number, firstS = 0, lastS: number | null = null): Promise<WorkoutChart> {
  const query = new URLSearchParams({ max_points: String(maxPoints), first_s: String(firstS) })
  if (lastS !== null) query.set('last_s', String(lastS))
  return request<WorkoutChart>('GET', `/api/v1/workouts/${id}/chart?${query}`)
}

export function useWorkout(id: number | null) {
  return useQuery({
    queryKey: [WORKOUT, id],
    queryFn: () => fetchWorkout(id as number),
    enabled: id !== null,
  })
}

/** How often to ask for the route again: every few seconds while it is pending, never otherwise. */
export function routePollInterval(found: WorkoutRoute | undefined): number | false {
  return found?.state === 'pending' ? ROUTE_POLL_MS : false
}

export function useWorkoutRoute(id: number | null) {
  return useQuery({
    queryKey: [WORKOUT_ROUTE, id],
    queryFn: () => fetchWorkoutRoute(id as number),
    enabled: id !== null,
    refetchInterval: (query: { state: { data: WorkoutRoute | undefined } }) => routePollInterval(query.state.data),
  })
}
