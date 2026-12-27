// `GET /api/v1/workouts` (a page of the list, of every year or of one, of a sport, with a name) and `GET /api/v1/calendar` (a month as six
// weeks), typed from the contract (openapi.ts). The server builds the calendar's grid and its week totals, and says
// which year a workout is of: the browser does no day arithmetic, it shows what it gets.
//
// The list's address says the year, the sport, the words of the search and the page
// (`/workouts?year=2025&sport=run&name=loop&page=3`), the calendar's the month
// (`/calendar?month=2025-03`): absolute links, so a view can be bookmarked and the back button works.
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { ask } from './freshness'
import { YEAR_MAX, YEAR_MIN, yearsOf } from './heatmap'
import { SPORTS, type Sport } from '../sport'
import type { components } from './openapi'

export type Workout = components['schemas']['Workout']
export type WorkoutPage = components['schemas']['WorkoutPage']
export type Calendar = components['schemas']['Calendar']
export type CalendarWeek = components['schemas']['CalendarWeek']
export type CalendarDay = components['schemas']['CalendarDay']
export type WeekTotals = components['schemas']['WeekTotals']

export const WORKOUTS = 'workouts'
export const CALENDAR = 'calendar'
export const PAGE_SIZE = 25
// The furthest page the address may ask for: the API takes offsets up to a million (api/workouts.py).
export const MAX_PAGE = Math.floor(1_000_000 / PAGE_SIZE)

// The longest text the names are searched for (the server's `SEARCH_MAX`; a test holds the two equal).
export const NAME_MAX = 100

/** What the list shows: one year (its local days) or every year (null), one sport or every one (null), the workouts
 * with these words in their name ('': every one), and the page of it. */
export type ListView = { year: number | null; sport: Sport | null; name: string; page: number }

export const WHOLE_LIST: ListView = { year: null, sport: null, name: '', page: 1 }

/** The view the address asks for: a year and a sport the server takes (else every one), the words searched for, cut to
 * what it takes, and a whole page number from 1 (anything else, abc, 0, -1, 1.5, a huge one, is 1). */
export function listView(params: URLSearchParams): ListView {
  const year = params.get('year')
  const sport = params.get('sport')
  const page = params.get('page')
  const asYear = year !== null && /^[0-9]{4}$/.test(year) ? Number(year) : null
  const asPage = page !== null && /^[1-9][0-9]{0,5}$/.test(page) ? Number(page) : 1
  return {
    year: asYear !== null && asYear >= YEAR_MIN && asYear <= YEAR_MAX ? asYear : null,
    sport: sport !== null && Object.hasOwn(SPORTS, sport) ? sport as Sport : null,
    name: [...(params.get('name') ?? '').trim()].slice(0, NAME_MAX).join('').trim(),
    page: asPage <= MAX_PAGE ? asPage : 1,
  }
}

function asked({ year, sport, name }: ListView): [string, string][] {
  const out: [string, string][] = []
  if (year !== null) out.push(['year', String(year)])
  if (sport !== null) out.push(['sport', sport])
  if (name !== '') out.push(['name', name])
  return out
}

/** The list's address for a view (absolute; the defaults left out). */
export function listHref(view: ListView): string {
  const query = new URLSearchParams(asked(view))
  if (view.page > 1) query.set('page', String(view.page))
  const text = query.toString()
  return text === '' ? '/workouts' : `/workouts?${text}`
}

/** The last page of a list of so many workouts (1 when there are none). */
export function lastPage(total: number): number {
  return Math.max(1, Math.ceil(total / PAGE_SIZE))
}

export function workoutsCall(view: ListView): string {
  const window: [string, string][] = [['offset', String((view.page - 1) * PAGE_SIZE)], ['limit', String(PAGE_SIZE)]]
  return `/api/v1/workouts?${new URLSearchParams([...window, ...asked(view)])}`
}

export function workoutsQuery(view: ListView) {
  return {
    queryKey: [WORKOUTS, view.year, view.sport, view.name, view.page],
    queryFn: ask<WorkoutPage>(workoutsCall(view)),
    placeholderData: keepPreviousData, // paging keeps the page shown until the next one is there
  }
}

export function useWorkouts(view: ListView) {
  return useQuery(workoutsQuery(view))
}

/** The years the calendar offers, newest first: from the first workout's to the later of today's and the last
 * workout's (the server's days: the year is their first four digits), and the one shown. */
export function calendarYears(first: string | null, last: string | null, today: string, shown: string): number[] {
  const end = last !== null && last > today ? last : today
  const years = yearsOf(first !== null && first < end ? first : end, end)
  return [...new Set([...years, Number(shown.slice(0, 4))])].sort((a, b) => b - a)
}

/** A month (1 to 12) of a year as the server takes it: "2025-03". */
export function monthOf(year: number, month: number): string {
  return `${String(year).padStart(4, '0')}-${String(month).padStart(2, '0')}`
}

/** `month`: "YYYY-MM"; null: the month of the athlete's today (the server's). */
export function calendarQuery(month: string | null) {
  return {
    queryKey: [CALENDAR, month],
    queryFn: ask<Calendar>(month === null ? '/api/v1/calendar' : `/api/v1/calendar?${new URLSearchParams({ month })}`),
    placeholderData: keepPreviousData,
  }
}

export function useCalendar(month: string | null, enabled = true) {
  return useQuery({ ...calendarQuery(month), enabled })
}
