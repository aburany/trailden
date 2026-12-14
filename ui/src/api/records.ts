// The records page (step 7c, phase B): `GET /api/v1/records` (each sport's records, all-time or in one year, and
// which sports have records of which years), `records/new` (what is new: the last 7 days), `streaks` and `totals`
// (the last weeks, months or years up to the athlete's today, every one listed: the server says which periods
// there are), and `records/check` (swim records fix, part 2: the all-time record holders that look wrong, and the
// workouts left out of the records; the switch that changes it is `api/workout.ts`). Typed from the contract
// (openapi.ts).
//
// The page's address says the sport, the year and the period (`/records?sport=run&year=2026&period=week`):
// absolute links, so a view can be bookmarked and the back button works.
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { SPORTS, type Sport } from '../sport'
import { request } from './client'
import type { components } from './openapi'

export type Records = components['schemas']['Records']
export type SportRecords = components['schemas']['SportRecords']
export type RecordRow = components['schemas']['RecordRow']
export type NewRecords = components['schemas']['NewRecords']
export type NewRecord = components['schemas']['NewRecord']
export type Streaks = components['schemas']['Streaks']
export type StreakDays = components['schemas']['StreakDays']
export type Totals = components['schemas']['Totals']
export type PeriodTotals = components['schemas']['PeriodTotals']
export type TotalsPeriod = components['schemas']['TotalsPeriod']
export type RecordsCheck = components['schemas']['RecordsCheck']
export type SuspectWorkout = components['schemas']['SuspectWorkout']
export type CheckedRecord = components['schemas']['CheckedRecord']
export type CheckReason = components['schemas']['CheckReason']
export type LeftOutWorkout = components['schemas']['LeftOutWorkout']

export const RECORDS = 'records'
export const RECORDS_NEW = 'records-new'
export const STREAKS = 'streaks'
export const TOTALS = 'totals'
export const RECORDS_CHECK = 'records-check'
export const TOTALS_MAX = 1000 // the server's cap (api/records.py)
export const YEAR_MIN = 1900 // the years the server takes (api/records.py)
export const YEAR_MAX = 9998

export const PERIODS: { key: TotalsPeriod; label: string }[] = [
  { key: 'week', label: 'Weeks' },
  { key: 'month', label: 'Months' },
  { key: 'year', label: 'Years' },
]
export const DEFAULT_PERIOD: TotalsPeriod = 'month'
// How many weeks or months the totals show (years: every year from the first workout's).
export const RECENT_PERIODS = 12

function isSport(text: string): text is Sport {
  return Object.hasOwn(SPORTS, text)
}

export type RecordsView = { sport: Sport | null; year: number | null; period: TotalsPeriod }

/** The view the address asks for: a sport the sport module names (else all sports), a year the server takes
 * (else all-time), a period (else the default). */
export function viewOf(params: URLSearchParams): RecordsView {
  const sport = params.get('sport')
  const year = params.get('year')
  const period = params.get('period')
  const asYear = year !== null && /^[0-9]{4}$/.test(year) ? Number(year) : null
  return {
    sport: sport !== null && isSport(sport) ? sport : null,
    year: asYear !== null && asYear >= YEAR_MIN && asYear <= YEAR_MAX ? asYear : null,
    period: PERIODS.find((p) => p.key === period)?.key ?? DEFAULT_PERIOD,
  }
}

/** The page's address for a view (absolute; the defaults left out). */
export function recordsHref(view: RecordsView): string {
  const query = new URLSearchParams()
  if (view.sport !== null) query.set('sport', view.sport)
  if (view.year !== null) query.set('year', String(view.year))
  if (view.period !== DEFAULT_PERIOD) query.set('period', view.period)
  const text = query.toString()
  return text === '' ? '/records' : `/records?${text}`
}

/** How many periods of totals to ask for: the last 12 weeks or months, or every year from the first workout's
 * to today's (the server's days: the year is their first four digits), at most the server's cap. */
export function periodCount(period: TotalsPeriod, today: string, firstWorkout: string | null): number {
  if (period !== 'year') return RECENT_PERIODS
  if (firstWorkout === null) return 1
  const years = Number(today.slice(0, 4)) - Number(firstWorkout.slice(0, 4)) + 1
  return Math.max(1, Math.min(TOTALS_MAX, years))
}

export function fetchRecords(sport: Sport | null, year: number | null): Promise<Records> {
  const query = new URLSearchParams()
  if (sport !== null) query.set('sport', sport)
  if (year !== null) query.set('year', String(year))
  const text = query.toString()
  return request<Records>('GET', text === '' ? '/api/v1/records' : `/api/v1/records?${text}`)
}

export function useRecords(sport: Sport | null, year: number | null) {
  return useQuery({
    queryKey: [RECORDS, sport, year],
    queryFn: () => fetchRecords(sport, year),
    placeholderData: keepPreviousData,
  })
}

export function useNewRecords() {
  return useQuery({ queryKey: [RECORDS_NEW], queryFn: () => request<NewRecords>('GET', '/api/v1/records/new') })
}

/** The check of the records: asked for again after the switch (`api/workout.ts`, `afterChoiceSettled`), and by
 * the frame when the records job it waited for is done (as every page's data). */
export function useRecordsCheck() {
  return useQuery({ queryKey: [RECORDS_CHECK], queryFn: () => request<RecordsCheck>('GET', '/api/v1/records/check') })
}

export function useStreaks() {
  return useQuery({ queryKey: [STREAKS], queryFn: () => request<Streaks>('GET', '/api/v1/streaks') })
}

export function useTotals(period: TotalsPeriod, count: number | null, sport: Sport | null) {
  return useQuery({
    queryKey: [TOTALS, period, count, sport],
    queryFn: () => request<Totals>('GET', `/api/v1/totals?${new URLSearchParams({
      period, count: String(count), scope: sport === null ? 'all' : `sport:${sport}`,
    })}`),
    enabled: count !== null,
    placeholderData: keepPreviousData,
  })
}
