// `GET /api/v1/workouts` (a page of the list) and `GET /api/v1/calendar` (a month as six weeks), typed from the
// contract (openapi.ts). The server builds the calendar's grid and its week totals: the browser does no day
// arithmetic, it shows what it gets.
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { request } from './client'
import type { components } from './openapi'

export type Workout = components['schemas']['Workout']
export type WorkoutPage = components['schemas']['WorkoutPage']
export type Calendar = components['schemas']['Calendar']
export type CalendarWeek = components['schemas']['CalendarWeek']
export type CalendarDay = components['schemas']['CalendarDay']
export type WeekTotals = components['schemas']['WeekTotals']

export const WORKOUTS = 'workouts'
export const CALENDAR = 'calendar'

export function fetchWorkouts(offset: number, limit: number): Promise<WorkoutPage> {
  const query = new URLSearchParams({ offset: String(offset), limit: String(limit) })
  return request<WorkoutPage>('GET', `/api/v1/workouts?${query}`)
}

/** `month`: "YYYY-MM"; null: the month of the athlete's today (the server's). */
export function fetchCalendar(month: string | null): Promise<Calendar> {
  return request<Calendar>('GET', month === null ? '/api/v1/calendar' : `/api/v1/calendar?${new URLSearchParams({ month })}`)
}

export function useWorkouts(offset: number, limit: number) {
  return useQuery({
    queryKey: [WORKOUTS, offset, limit],
    queryFn: () => fetchWorkouts(offset, limit),
    placeholderData: keepPreviousData, // paging keeps the page shown until the next one is there
  })
}

export function useCalendar(month: string | null, enabled = true) {
  return useQuery({
    queryKey: [CALENDAR, month],
    queryFn: () => fetchCalendar(month),
    placeholderData: keepPreviousData,
    enabled,
  })
}
