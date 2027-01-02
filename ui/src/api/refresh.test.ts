// Page fixes, C4: every question of a page, asked again for an answer it already shows (the frame asks for all of
// them when a recompute ends), is a background call: a server that can't be reached never reloads the page, and
// the answer stays. Its first question is the page's own: that one reloads, once.
import { QueryClient, type QueryKey } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

let fails: boolean
let reloads: number

beforeEach(() => {
  vi.resetModules() // the reload guard lives in the client's module: a fresh one per test
  fails = false
  reloads = 0
  vi.stubGlobal('fetch', async () => (fails
    ? new Response('<!doctype html><title>502</title>', { status: 502, headers: { 'Content-Type': 'text/html' } })
    : new Response('{"made": "up"}', { headers: { 'Content-Type': 'application/json' } })))
  vi.stubGlobal('window', {
    location: { href: 'https://trailden.example.invalid/', reload: () => { reloads += 1 } },
    sessionStorage: { getItem: () => null, setItem: () => undefined },
    addEventListener: () => undefined,
  })
  vi.stubGlobal('navigator', { onLine: true })
  vi.spyOn(console, 'warn').mockImplementation(() => undefined)
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

type Query = { queryKey: QueryKey; queryFn: (context: never) => Promise<unknown> }

/** Every question the pages ask, by name. */
async function questions(): Promise<Record<string, Query>> {
  const { exploredQuery } = await import('./explored')
  const { fitnessChartQuery, fitnessDayQuery } = await import('./fitness')
  const { garminSyncQuery } = await import('./garminSync')
  const { healthQuery } = await import('./health')
  const { heatmapQuery } = await import('./heatmap')
  const { homeQuery } = await import('./home')
  const { meQuery } = await import('./me')
  const { progressQuery } = await import('./progress')
  const { milestonesQuery, newRecordsQuery, recordsCheckQuery, recordsQuery, streaksQuery, totalsQuery } = await import('./records')
  const { thresholdOffersQuery, thresholdsQuery } = await import('./thresholds')
  const { workoutChartQuery, workoutQuery, workoutRouteQuery } = await import('./workout')
  const { calendarQuery, workoutsQuery } = await import('./workouts')
  const { sleepMonthQuery, sleepNightQuery, sleepQuery } = await import('./sleep')
  const { weightQuery } = await import('./weight')
  const { withingsQuery } = await import('./withings')
  const all = {
    calendar: calendarQuery(null), explored: exploredQuery(2026, null), fitness: fitnessChartQuery('all', { first: '2026-01-01', last: '2026-01-02', capped: false }),
    fitnessDay: fitnessDayQuery('all', '2026-01-01'), garminSync: garminSyncQuery, health: healthQuery, heatmap: heatmapQuery(2026), home: homeQuery, me: meQuery, milestones: milestonesQuery, newRecords: newRecordsQuery, progress: progressQuery,
    records: recordsQuery(null, null), recordsCheck: recordsCheckQuery, sleep: sleepQuery, sleepMonth: sleepMonthQuery('2026-12'), sleepNight: sleepNightQuery('2026-12-20'), streaks: streaksQuery,
    thresholdOffers: thresholdOffersQuery('open'), thresholds: thresholdsQuery, totals: totalsQuery('week', 12, null, 0),
    weight: weightQuery, withings: withingsQuery, workout: workoutQuery(7), workoutChart: workoutChartQuery(7, 100, null),
    workoutRoute: workoutRouteQuery(7), workouts: workoutsQuery({ year: null, sport: null, name: '', page: 1 }),
  }
  return all as unknown as Record<string, Query>
}

const NAMES = ['calendar', 'explored', 'fitness', 'fitnessDay', 'garminSync', 'health', 'heatmap', 'home', 'me', 'milestones', 'newRecords', 'progress', 'records', 'recordsCheck', 'sleep', 'sleepMonth', 'sleepNight', 'streaks',
  'thresholdOffers', 'thresholds', 'totals', 'weight', 'withings', 'workout', 'workoutChart', 'workoutRoute', 'workouts']

describe('a question beside a page', () => {
  it('never reloads it, not even when its first answer fails', async () => {
    const { askBeside } = await import('./freshness')
    await expect(askBeside('/api/v1/thresholds/offers?offers=open')()).resolves.toEqual({ made: 'up' })
    fails = true
    await expect(askBeside('/api/v1/thresholds/offers?offers=open')()).rejects.toMatchObject({ name: 'ServerUnreachable' })
    expect(reloads).toBe(0)
  })
})

describe('a page\'s questions', () => {
  it('are all here', async () => {
    expect(Object.keys(await questions())).toEqual(NAMES)
  })

  it.each(NAMES)('%s: asked again, a failure keeps the answer and never reloads', async (name) => {
    const { queryKey, queryFn } = (await questions())[name]
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const ask = () => client.fetchQuery({ queryKey, queryFn: queryFn as never, staleTime: 0 })
    const answer = await ask()
    fails = true
    await expect(ask()).rejects.toMatchObject({ name: 'ServerUnreachable' })
    expect(reloads).toBe(0)
    expect(client.getQueryData(queryKey)).toEqual(answer)
    client.clear()
  })

  it.each(NAMES)('%s: a first question that fails still reloads, once', async (name) => {
    const { queryKey, queryFn } = (await questions())[name]
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    fails = true
    await expect(client.fetchQuery({ queryKey, queryFn: queryFn as never })).rejects.toMatchObject({ name: 'ServerUnreachable' })
    expect(reloads).toBe(1)
    client.clear()
  })
})
