// The records page (step 7c, phase B): `GET /api/v1/records` (each sport's records, all-time or in one year, and
// which sports have records of which years), `records/new` (what is new: the last 7 days), `streaks` and `totals`
// (the last weeks, months or years up to the athlete's today, every one listed: the server says which periods
// there are), `records/milestones` (the round numbers reached, the Eddington numbers, the best months and years; its
// words are `src/milestones.ts`'s), and `records/check` (swim records fix, part 2: the all-time record holders that look wrong, and the
// workouts left out of the records; the switch that changes it is `api/workout.ts`). Typed from the contract
// (openapi.ts).
//
// The page's address says the sport, the year, the period and how far back the totals are turned
// (`/records?sport=run&year=2026&period=week&back=2`): absolute links, so a view can be bookmarked and the back
// button works.
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { SPORTS, type Sport } from '../sport'
import { ask } from './freshness'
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
export type Milestones = components['schemas']['Milestones']

export const RECORDS = 'records'
export const RECORDS_NEW = 'records-new'
export const STREAKS = 'streaks'
export const TOTALS = 'totals'
export const RECORDS_CHECK = 'records-check'
export const RECORDS_MILESTONES = 'records-milestones'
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
// The furthest the totals page back, in pages of RECENT_PERIODS: the server skips at most 10,000 periods.
export const BACK_MAX = Math.floor(10_000 / RECENT_PERIODS)

function isSport(text: string): text is Sport {
  return Object.hasOwn(SPORTS, text)
}

/** `back`: how many pages of 12 weeks or months the totals are turned back (0: the last ones). */
export type RecordsView = { sport: Sport | null; year: number | null; period: TotalsPeriod; back: number }

/** The view the address asks for: a sport the sport module names (else all sports), a year the server takes
 * (else all-time), a period (else the default), a page of the totals (else the last weeks or months; never for
 * the years, which are all listed). */
export function viewOf(params: URLSearchParams): RecordsView {
  const sport = params.get('sport')
  const year = params.get('year')
  const period = params.get('period')
  const asYear = year !== null && /^[0-9]{4}$/.test(year) ? Number(year) : null
  const back = params.get('back')
  const asBack = back !== null && /^[1-9][0-9]{0,3}$/.test(back) ? Number(back) : 0
  const asPeriod = PERIODS.find((p) => p.key === period)?.key ?? DEFAULT_PERIOD
  return {
    sport: sport !== null && isSport(sport) ? sport : null,
    year: asYear !== null && asYear >= YEAR_MIN && asYear <= YEAR_MAX ? asYear : null,
    period: asPeriod,
    back: asPeriod === 'year' || asBack > BACK_MAX ? 0 : asBack,
  }
}

/** The page's address for a view (absolute; the defaults left out). */
export function recordsHref(view: RecordsView): string {
  const query = new URLSearchParams()
  if (view.sport !== null) query.set('sport', view.sport)
  if (view.year !== null) query.set('year', String(view.year))
  if (view.period !== DEFAULT_PERIOD) query.set('period', view.period)
  if (view.back > 0 && view.period !== 'year') query.set('back', String(view.back))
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

export function recordsQuery(sport: Sport | null, year: number | null) {
  const query = new URLSearchParams()
  if (sport !== null) query.set('sport', sport)
  if (year !== null) query.set('year', String(year))
  const text = query.toString()
  return { queryKey: [RECORDS, sport, year], queryFn: ask<Records>(text === '' ? '/api/v1/records' : `/api/v1/records?${text}`) }
}

export function useRecords(sport: Sport | null, year: number | null) {
  return useQuery({ ...recordsQuery(sport, year), placeholderData: keepPreviousData })
}

export const newRecordsQuery = { queryKey: [RECORDS_NEW], queryFn: ask<NewRecords>('/api/v1/records/new') }

export function useNewRecords() {
  return useQuery(newRecordsQuery)
}

export const recordsCheckQuery = { queryKey: [RECORDS_CHECK], queryFn: ask<RecordsCheck>('/api/v1/records/check') }

/** The check of the records: asked for again after the switch (`api/workout.ts`, `afterChoiceSettled`), and by
 * the frame when the records job it waited for is done (as every page's data). */
export function useRecordsCheck() {
  return useQuery(recordsCheckQuery)
}

/** What the check's section shows under a sport (null: all sports), or null for nothing (page fixes, C1): the
 * records that look wrong only where they are checked (`checked`: swims, for now), and every workout left out of
 * the records of that sport, checked or not, so it can always be put back from there. */
export function checkShown(found: RecordsCheck, sport: Sport | null):
{ checked: boolean; suspects: SuspectWorkout[]; left_out: LeftOutWorkout[] } | null {
  const checked = sport === null || found.sports.includes(sport)
  const suspects = checked ? found.suspects.filter((one) => sport === null || one.sport === sport) : []
  const left_out = found.left_out.filter((one) => sport === null || one.sport === sport)
  return suspects.length === 0 && left_out.length === 0 ? null : { checked, suspects, left_out }
}

export const streaksQuery = { queryKey: [STREAKS], queryFn: ask<Streaks>('/api/v1/streaks') }

export function useStreaks() {
  return useQuery(streaksQuery)
}

/** Every sport's at once, so the page's sport picker asks nothing. */
export const milestonesQuery = { queryKey: [RECORDS_MILESTONES], queryFn: ask<Milestones>('/api/v1/records/milestones') }

export function useMilestones() {
  return useQuery(milestonesQuery)
}

/** `skip`: how many of the last periods to pass over (`back` pages of RECENT_PERIODS). */
export function totalsQuery(period: TotalsPeriod, count: number | null, sport: Sport | null, skip: number) {
  const query = new URLSearchParams({
    period, count: String(count), scope: sport === null ? 'all' : `sport:${sport}`, skip: String(skip),
  })
  return { queryKey: [TOTALS, period, count, sport, skip], queryFn: ask<Totals>(`/api/v1/totals?${query}`) }
}

export function useTotals(period: TotalsPeriod, count: number | null, sport: Sport | null, skip: number) {
  return useQuery({ ...totalsQuery(period, count, sport, skip), enabled: count !== null, placeholderData: keepPreviousData })
}

/** The addresses of the 12 weeks or months after and before the ones shown (null: there are none), or null when
 * one page holds them all (page fixes, S5). `oldest`: the first day of the oldest one shown; `firstWorkout`: the
 * first workout's day: once a page starts on or before it, there is nothing further back. Years are never paged:
 * every one is listed. */
export function totalsPages(view: RecordsView, oldest: string, firstWorkout: string | null):
{ later: string | null; earlier: string | null } | null {
  if (view.period === 'year') return null
  const more = firstWorkout !== null && oldest > firstWorkout && view.back < BACK_MAX
  if (view.back === 0 && !more) return null
  return {
    later: view.back === 0 ? null : recordsHref({ ...view, back: view.back - 1 }),
    earlier: more ? recordsHref({ ...view, back: view.back + 1 }) : null,
  }
}
