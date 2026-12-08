// The form chart (step 7c): `GET /api/v1/fitness` (one scope's load, fitness, fatigue and form, one value a
// day, and a sport's usual level of form) and `GET /api/v1/fitness/day` (one day of it explained: which
// workouts moved its fitness and its fatigue, by how much, and what its form and its usual level are made
// from). Typed from the contract (openapi.ts).
//
// The page's address says the sport and the range (`/fitness?sport=run&range=3m`): absolute links, so a view can
// be bookmarked and the back button works. The range's days come from the server's today and first workout day
// (`me`): calendar arithmetic on the server's days (format/units.ts), never a day read from the browser's clock.
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { addDays, daysFromTo, type Day } from '../format/units'
import { SPORTS, type Sport } from '../sport'
import { request } from './client'
import type { components } from './openapi'

export type FitnessChart = components['schemas']['FitnessChart']
export type FitnessDay = components['schemas']['FitnessDay']
export type FitnessScope = components['schemas']['FitnessScope']
export type Contributions = components['schemas']['Contributions']
export type WorkoutShare = components['schemas']['WorkoutShare']
export type UsualReason = components['schemas']['UsualReason']

export const FITNESS_CHART = 'fitness-chart'
export const FITNESS_DAY = 'fitness-day'
export const ALL: FitnessScope = 'all'
// The longest range the server answers (api/fitness.py, RANGE_DAYS_MAX): "everything" over a longer history
// shows its last days up to this.
export const RANGE_DAYS_MAX = 7320

export type RangeKey = '3m' | '1y' | 'all'
export const RANGES: { key: RangeKey; label: string; days: number | null }[] = [
  { key: '3m', label: '3 months', days: 91 },
  { key: '1y', label: 'A year', days: 365 },
  { key: 'all', label: 'Everything', days: null },
]
export const DEFAULT_RANGE: RangeKey = '1y'

/** The range the address asks for (`?range=`): one of RANGES, else the default. */
export function rangeKey(text: string | null): RangeKey {
  return RANGES.find((range) => range.key === text)?.key ?? DEFAULT_RANGE
}

export type DayRange = { first: Day; last: Day; capped: boolean }

/** The days of a range up to the athlete's today: the last 91 or 365 days, or everything from the first
 * workout's day (at most RANGE_DAYS_MAX days: `capped` says when the history is longer). */
export function rangeOf(key: RangeKey, today: Day, firstWorkout: Day | null): DayRange {
  const days = RANGES.find((range) => range.key === key)?.days ?? null
  if (days !== null) return { first: addDays(today, -(days - 1)), last: today, capped: false }
  const first = firstWorkout ?? today
  if (first > today) return { first: today, last: today, capped: false }
  if (daysFromTo(first, today) > RANGE_DAYS_MAX) {
    return { first: addDays(today, -(RANGE_DAYS_MAX - 1)), last: today, capped: true }
  }
  return { first, last: today, capped: false }
}

function isSport(text: string): text is Sport {
  return Object.hasOwn(SPORTS, text)
}

/** The scope the address asks for (`?sport=run`): a sport the sport module names, else the classic number. */
export function scopeOf(text: string | null): FitnessScope {
  return text !== null && isSport(text) ? (`sport:${text}` as FitnessScope) : ALL
}

/** The sport of a scope, or null for the classic number. */
export function sportOf(scope: FitnessScope): Sport | null {
  const name = scope.startsWith('sport:') ? scope.slice('sport:'.length) : ''
  return isSport(name) ? name : null
}

/** The page's address for a sport and a range (absolute; the defaults left out). */
export function fitnessHref(scope: FitnessScope, range: RangeKey): string {
  const query = new URLSearchParams()
  const sport = sportOf(scope)
  if (sport !== null) query.set('sport', sport)
  if (range !== DEFAULT_RANGE) query.set('range', range)
  const text = query.toString()
  return text === '' ? '/fitness' : `/fitness?${text}`
}

export function fetchFitnessChart(scope: FitnessScope, first: Day, last: Day): Promise<FitnessChart> {
  return request<FitnessChart>('GET', `/api/v1/fitness?${new URLSearchParams({ scope, first, last })}`)
}

export function fetchFitnessDay(scope: FitnessScope, day: Day): Promise<FitnessDay> {
  return request<FitnessDay>('GET', `/api/v1/fitness/day?${new URLSearchParams({ scope, day })}`)
}

export function useFitnessChart(scope: FitnessScope, range: DayRange | null) {
  return useQuery({
    queryKey: [FITNESS_CHART, scope, range?.first ?? null, range?.last ?? null],
    queryFn: () => fetchFitnessChart(scope, (range as DayRange).first, (range as DayRange).last),
    enabled: range !== null,
    placeholderData: keepPreviousData, // another sport or range keeps the chart shown until it is there
  })
}

export function useFitnessDay(scope: FitnessScope, day: Day | null) {
  return useQuery({
    queryKey: [FITNESS_DAY, scope, day],
    queryFn: () => fetchFitnessDay(scope, day as Day),
    enabled: day !== null,
  })
}

/** The words of a day without a usual level (the server's codes). */
export const USUAL_WHY: Record<UsualReason, string> = {
  not_settled: 'the history is still building up',
  not_enough_fitness: 'the sport has no form that day (its fitness is under 5)',
  outdated: 'the numbers come from an older version of the app\'s maths',
  no_rows: 'a number it is made from is missing',
  refused: 'it could not be worked out',
}
