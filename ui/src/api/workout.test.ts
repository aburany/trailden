import { MutationObserver, QueryClient, QueryObserver, type QueryKey } from '@tanstack/react-query'
import { afterEach, describe, expect, it } from 'vitest'
import { ApiError, ServerUnreachable } from './client'
import { FRESHNESS, POLL_STALLED_MS, type Freshness } from './freshness'
import { RECORDS, RECORDS_CHECK, RECORDS_NEW } from './records'
import {
  ROUTE_POLL_MS,
  WORKOUT,
  WORKOUT_CHART,
  WORKOUT_ROUTE,
  afterChoice,
  afterChoiceSettled,
  afterNotTraining,
  afterNotTrainingSettled,
  afterSave,
  afterSettled,
  choiceOptions,
  routePollInterval,
  saveEditOptions,
  workoutId,
  type ChoiceSent,
  type NotTrainingAnswer,
  type RecordsChoiceAnswer,
  type WorkoutDetail,
  type WorkoutEditIn,
  type WorkoutRoute,
} from './workout'
import { CALENDAR, WORKOUTS } from './workouts'

const ROUTE: WorkoutRoute = { state: 'route', outdated: false, indoor: false, box: null, segments: [] }
const FRESH: Freshness = { pending: false, stalled: false, why: [], outdated: false, changed: 'a' }
const ID = 7
// The page's answer: only what the save's callbacks read.
const SAVED = { records_pending: true, edit: { name: 'Hill repeats', sport_override: 'other', rpe: 7.5 } } as unknown as WorkoutDetail
const EDIT = { name: 'Hill repeats', sport_override: 'other', rpe: 7.5 } as WorkoutEditIn

let clients: QueryClient[] = []

function newClient(): QueryClient {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  clients.push(client)
  return client
}

afterEach(() => {
  for (const client of clients) client.clear()
  clients = []
})

/** A query the page shows (an observer), holding an answer, whose next call never answers. */
function shown(client: QueryClient, queryKey: QueryKey, data: unknown): () => void {
  client.setQueryData(queryKey, data)
  const observer = new QueryObserver(client, { queryKey, queryFn: () => new Promise(() => undefined), staleTime: Infinity })
  return observer.subscribe(() => undefined)
}

describe('the workout page\'s address and its route', () => {
  it('asks for a workout only with a whole number from 1 in the address', () => {
    expect(['1', '42', '9007199254740991'].map(workoutId)).toEqual([1, 42, 9007199254740991])
    for (const text of [undefined, '', '0', '-1', '01', '1.5', '1e3', 'abc', ' 7', '9007199254740993',
      '99999999999999999999999999999']) {
      expect(workoutId(text)).toBeNull()
    }
  })

  it('asks for the route again only while it is pending, slowly while the worker is stalled (review of 7b, M1)', () => {
    const pending: WorkoutRoute = { ...ROUTE, state: 'pending', indoor: null }
    expect(routePollInterval(pending)).toBe(ROUTE_POLL_MS)
    expect(routePollInterval(pending, FRESH)).toBe(ROUTE_POLL_MS)
    expect(routePollInterval(pending, { ...FRESH, pending: true, stalled: true, why: ['worker_silent'] })).toBe(POLL_STALLED_MS)
    // Missing: nothing will make it before the next update, so the page never asks again.
    expect(routePollInterval({ ...pending, state: 'missing' })).toBe(false)
    expect(routePollInterval({ ...pending, state: 'missing' }, { ...FRESH, pending: true })).toBe(false)
    expect(routePollInterval(ROUTE)).toBe(false)
    expect(routePollInterval({ ...ROUTE, state: 'none' })).toBe(false)
    expect(routePollInterval(undefined)).toBe(false)
  })
})

describe('the edit form\'s save', () => {
  it('sets the freshness the frame holds to pending when the records wait, so it sees them done (review of 7b, S2)', () => {
    const client = newClient()
    client.setQueryData(FRESHNESS, { ...FRESH, outdated: true })
    afterSave(client, ID, SAVED)
    expect(client.getQueryData([WORKOUT, ID])).toBe(SAVED)
    expect(client.getQueryData(FRESHNESS)).toEqual({ pending: true, stalled: false, why: [], outdated: true, changed: 'a' })
    // A new name alone queues nothing: no "updating".
    client.setQueryData(FRESHNESS, FRESH)
    afterSave(client, ID, { ...SAVED, records_pending: false })
    expect(client.getQueryData(FRESHNESS)).toEqual(FRESH)
  })

  it('asks again for the page too, also after a failed save that may have stored the edit (review of 7b, S6)', () => {
    for (const error of [null, new ApiError(500, 'internal_error'), new ServerUnreachable('no answer from the server')]) {
      const client = newClient()
      const keys: QueryKey[] = [FRESHNESS, [WORKOUT, ID], [WORKOUT_ROUTE, ID], [WORKOUT_CHART, ID, 1000, null, null],
        [WORKOUTS, 0], [CALENDAR, null]]
      for (const key of keys) client.setQueryData(key, {})
      afterSettled(client, ID, error)
      expect(keys.map((key) => client.getQueryState(key)?.isInvalidated)).toEqual(keys.map(() => true))
    }
    // The server said no (a 4xx): nothing was stored, nothing to ask again.
    const client = newClient()
    client.setQueryData([WORKOUT, ID], {})
    afterSettled(client, ID, new ApiError(409, 'busy'))
    expect(client.getQueryState([WORKOUT, ID])?.isInvalidated).toBe(false)
  })

  it('answers as soon as the server did, without waiting for what it asks again (review of 7b, S6)', async () => {
    const client = newClient()
    // The page's queries are shown, and their next answers never come (a slow server).
    const stops = [shown(client, FRESHNESS, FRESH), shown(client, [WORKOUT, ID], SAVED), shown(client, [WORKOUT_ROUTE, ID], ROUTE),
      shown(client, [WORKOUTS, 0], {}), shown(client, [CALENDAR, null], {})]
    const save = new MutationObserver(client, { ...saveEditOptions(client, ID), mutationFn: async (_edit: WorkoutEditIn) => SAVED })
    const answered = await Promise.race([
      save.mutate(EDIT).then(() => 'answered'),
      new Promise((resolve) => setTimeout(() => resolve('waited'), 500)),
    ])
    expect(answered).toBe('answered')
    expect(client.isFetching()).toBeGreaterThan(0) // they were asked again, and still are
    for (const stop of stops) stop()
  })
})

describe('the switch "Leave out of records" (swim records fix, part 2)', () => {
  const LEFT_OUT: RecordsChoiceAnswer = { workout_id: ID, records_choice: 'left_out', records_pending: true }
  const PAGE = { records_choice: 'none', records_pending: false, workout: { id: ID } } as unknown as WorkoutDetail

  it('shows the new word on the workout\'s page at once, and "updating" when the records job waits', () => {
    const client = newClient()
    client.setQueryData(FRESHNESS, FRESH)
    client.setQueryData([WORKOUT, ID], PAGE)
    afterChoice(client, LEFT_OUT)
    expect(client.getQueryData<WorkoutDetail>([WORKOUT, ID])).toEqual({ ...PAGE, records_choice: 'left_out', records_pending: true })
    expect(client.getQueryData(FRESHNESS)).toEqual({ pending: true, stalled: false, why: [], outdated: false, changed: 'a' })
    // "It's fine" changes no record: nothing waits, no "updating". A page not held is not made up.
    client.setQueryData(FRESHNESS, FRESH)
    afterChoice(client, { workout_id: ID + 1, records_choice: 'fine', records_pending: false })
    expect(client.getQueryData([WORKOUT, ID + 1])).toBeUndefined()
    expect(client.getQueryData(FRESHNESS)).toEqual(FRESH)
  })

  it('asks again for the check, the records and the page, also after a failure that may have stored it', () => {
    for (const error of [null, new ApiError(500, 'internal_error'), new ServerUnreachable('no answer from the server')]) {
      const client = newClient()
      const keys: QueryKey[] = [FRESHNESS, [WORKOUT, ID], [RECORDS_CHECK], [RECORDS, null, null], [RECORDS_NEW]]
      for (const key of keys) client.setQueryData(key, {})
      afterChoiceSettled(client, ID, error)
      expect(keys.map((key) => client.getQueryState(key)?.isInvalidated)).toEqual(keys.map(() => true))
    }
    const client = newClient()
    client.setQueryData([RECORDS_CHECK], {})
    afterChoiceSettled(client, ID, new ApiError(409, 'busy'))
    expect(client.getQueryState([RECORDS_CHECK])?.isInvalidated).toBe(false)
  })

  it('answers as soon as the server did, and asks again for the workout it was for', async () => {
    const client = newClient()
    const stops = [shown(client, FRESHNESS, FRESH), shown(client, [WORKOUT, ID], PAGE), shown(client, [RECORDS_CHECK], {})]
    const choose = new MutationObserver(client, { ...choiceOptions(client), mutationFn: async (_sent: ChoiceSent) => LEFT_OUT })
    const answered = await Promise.race([
      choose.mutate({ id: ID, choice: 'left_out' }).then(() => 'answered'),
      new Promise((resolve) => setTimeout(() => resolve('waited'), 500)),
    ])
    expect(answered).toBe('answered')
    expect(client.getQueryState([WORKOUT, ID])?.isInvalidated).toBe(true)
    expect(client.isFetching()).toBeGreaterThan(0)
    for (const stop of stops) stop()
  })
})

describe('the switch "Not training"', () => {
  const SET: NotTrainingAnswer = { workout_id: ID, not_training: true, pending: true }
  const PAGE = {
    records_choice: 'left_out', records_pending: false, load_method: 'heart_rate', load_confidence: 'high', new_squares: 5,
    workout: { id: ID, has_file: true, not_training: false, load_points: 71, distance_m: 9000 },
  } as unknown as WorkoutDetail

  it('shows it on the workout\'s page at once, with no load, and "updating" while the numbers wait', () => {
    const client = newClient()
    client.setQueryData(FRESHNESS, FRESH)
    client.setQueryData([WORKOUT, ID], PAGE)
    afterNotTraining(client, SET)
    expect(client.getQueryData<WorkoutDetail>([WORKOUT, ID])).toEqual({
      ...PAGE, records_pending: true, load_method: null, load_confidence: null, new_squares: null,
      workout: { ...PAGE.workout, not_training: true, load_points: null },
    })
    expect(client.getQueryData(FRESHNESS)).toEqual({ pending: true, stalled: false, why: [], outdated: false, changed: 'a' })
    // One entered by hand is in no record: none is being worked out. A page not held is not made up.
    client.setQueryData([WORKOUT, ID], { ...PAGE, workout: { ...PAGE.workout, has_file: false } })
    afterNotTraining(client, SET)
    expect(client.getQueryData<WorkoutDetail>([WORKOUT, ID])?.records_pending).toBe(false)
    client.setQueryData(FRESHNESS, FRESH)
    afterNotTraining(client, { workout_id: ID + 1, not_training: false, pending: false })
    expect(client.getQueryData([WORKOUT, ID + 1])).toBeUndefined()
    expect(client.getQueryData(FRESHNESS)).toEqual(FRESH)
  })

  it('asks every page\'s numbers again, never its line and charts, also after a failure that may have stored it', () => {
    const asked: QueryKey[] = [FRESHNESS, [WORKOUT, ID], [RECORDS_CHECK], [RECORDS, null, null], [CALENDAR, null], ['home'], ['fitness'], ['a page to come']]
    const kept: QueryKey[] = [[WORKOUT_ROUTE, ID], [WORKOUT_CHART, ID, 400, null, null]]
    for (const error of [null, new ApiError(500, 'internal_error'), new ServerUnreachable('no answer from the server')]) {
      const client = newClient()
      for (const key of [...asked, ...kept]) client.setQueryData(key, {})
      afterNotTrainingSettled(client, error)
      expect(asked.map((key) => client.getQueryState(key)?.isInvalidated)).toEqual(asked.map(() => true))
      expect(kept.map((key) => client.getQueryState(key)?.isInvalidated)).toEqual([false, false])
    }
    const client = newClient()
    client.setQueryData([CALENDAR, null], {})
    afterNotTrainingSettled(client, new ApiError(409, 'busy'))
    expect(client.getQueryState([CALENDAR, null])?.isInvalidated).toBe(false)
  })
})
