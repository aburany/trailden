// One workout's page (step 7b): `GET /api/v1/workouts/<id>` (the workout, its edit, what its file said, its
// records at the time, whether its rows are out of date), `.../route` (the line for its map), `.../chart` (its
// thinned streams, for its charts; a zoom asks again for its window), `PUT .../edit` (the edit form), `PUT
// .../records-choice` (the switch, swim records fix part 2: his word on its records, from its page or the records
// page's check) and `PUT .../not-training` (the switch "Not training"). Typed from the contract (openapi.ts).
//
// The route answer holds positions (where the athlete trains): it goes to the map and nowhere else (never a log,
// never the address). While it is `pending` (no line yet, and a recompute of the athlete waits or runs: after an
// update every workout waits for minutes) the page asks for it again every few seconds, so the map appears by
// itself; every half minute while the worker is stalled. `missing` (no line, and nothing will make it before the
// next update) is never asked again (review of 7b, M1). Those asks are polls: background calls that never reload
// the page (client.ts, review of 7b, M2).
import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from '@tanstack/react-query'
import { ApiError, request } from './client'
import { EXPLORED } from './explored'
import { FRESHNESS, POLL_STALLED_MS, ask, useFreshnessAnswer, type Freshness } from './freshness'
import { RECORDS, RECORDS_CHECK, RECORDS_NEW } from './records'
import { CALENDAR, WORKOUTS } from './workouts'
import type { components } from './openapi'

export type WorkoutDetail = components['schemas']['WorkoutDetail']
export type RecordBadge = components['schemas']['RecordBadge']
export type WorkoutRoute = components['schemas']['WorkoutRoute']
export type RouteSegment = components['schemas']['RouteSegment']
export type RouteBox = components['schemas']['RouteBox']
export type WorkoutChart = components['schemas']['WorkoutChart']
export type ChartData = components['schemas']['ChartData']
export type ChartSeries = components['schemas']['ChartSeries']
export type ChartChannels = components['schemas']['ChartChannels']
export type WorkoutEditIn = components['schemas']['WorkoutEditIn']
export type RecordsChoice = components['schemas']['RecordsChoice']
export type RecordsChoiceAnswer = components['schemas']['RecordsChoiceAnswer']
export type NotTrainingAnswer = components['schemas']['NotTrainingAnswer']

export const WORKOUT = 'workout'
export const WORKOUT_ROUTE = 'workout-route'
export const WORKOUT_CHART = 'workout-chart'
export const CHART_POINTS_MAX = 2000 // the server's cap (api/workout.py)
export const ROUTE_POLL_MS = 5_000 // while the route is pending
// The largest id the API takes (a bigint); a page address with anything else asks nothing (`workoutId`).
const ID_SHAPE = /^[1-9][0-9]{0,17}$/

/** The workout's id from the page's address: a whole number from 1, else null (no call is made for it). */
export function workoutId(text: string | undefined): number | null {
  if (text === undefined || !ID_SHAPE.test(text)) return null
  const id = Number(text)
  return Number.isSafeInteger(id) ? id : null
}

/** The streams thinned to at most `maxPoints` buckets (the server caps it at 2000), of the window from `firstS` up
 * to, not including, `lastS` (the end when null). */
function chartCall(id: number | null, maxPoints: number, firstS: number, lastS: number | null): string {
  const query = new URLSearchParams({ max_points: String(maxPoints), first_s: String(firstS) })
  if (lastS !== null) query.set('last_s', String(lastS))
  return `/api/v1/workouts/${id}/chart?${query}`
}

export function workoutQuery(id: number | null) {
  return { queryKey: [WORKOUT, id], queryFn: ask<WorkoutDetail>(`/api/v1/workouts/${id}`) }
}

export function useWorkout(id: number | null) {
  return useQuery({ ...workoutQuery(id), enabled: id !== null })
}

/** How often to ask for the route again: only while it is pending (a recompute waits or runs), every few seconds,
 * or every half minute while the freshness answer says the worker is stalled (as that answer's own poll); never
 * otherwise (`missing` too: nothing will make it before the next update). */
export function routePollInterval(found: WorkoutRoute | undefined, freshness?: Freshness): number | false {
  if (found?.state !== 'pending') return false
  return freshness?.stalled === true ? POLL_STALLED_MS : ROUTE_POLL_MS
}

export function workoutRouteQuery(id: number | null) {
  return { queryKey: [WORKOUT_ROUTE, id], queryFn: ask<WorkoutRoute>(`/api/v1/workouts/${id}/route`) }
}

export function useWorkoutRoute(id: number | null) {
  // The frame's freshness answer (no call or poll of its own: the frame asks it): stalled slows this poll too.
  const freshness = useFreshnessAnswer().data
  return useQuery({
    ...workoutRouteQuery(id),
    enabled: id !== null,
    refetchInterval: (query: { state: { data: WorkoutRoute | undefined } }) => routePollInterval(query.state.data, freshness),
  })
}

/** The window of a chart, in seconds of the workout's grid: from `first` up to, not including, `last`; null: the
 * whole workout. */
export type ChartWindow = { first: number; last: number } | null

export function workoutChartQuery(id: number | null, maxPoints: number, window: ChartWindow) {
  const points = Math.max(1, Math.min(CHART_POINTS_MAX, Math.round(maxPoints)))
  return {
    queryKey: [WORKOUT_CHART, id, points, window?.first ?? null, window?.last ?? null],
    queryFn: ask<WorkoutChart>(chartCall(id, points, window?.first ?? 0, window?.last ?? null)),
  }
}

export function useWorkoutChart(id: number | null, maxPoints: number, window: ChartWindow) {
  return useQuery({
    ...workoutChartQuery(id, maxPoints, window),
    enabled: id !== null,
    placeholderData: keepPreviousData, // a zoom keeps the chart shown until the finer one is there
  })
}

export function saveWorkoutEdit(id: number, edit: WorkoutEditIn): Promise<WorkoutDetail> {
  return request<WorkoutDetail>('PUT', `/api/v1/workouts/${id}/edit`, edit)
}

/** After a save the server answered: its answer is the workout's page, worked out again, and replaces the page's
 * at once. When it says the records wait for the worker (the sport or the RPE changed), the freshness answer the
 * frame holds is set to pending before it is asked again (review of 7b, S2): the frame then always sees pending
 * turn into done, and asks the pages for their data again, so "the records are being worked out" goes, also when
 * the worker was done before the first new freshness answer. A new name alone queues nothing: no "updating". */
export function afterSave(client: QueryClient, id: number, found: WorkoutDetail): void {
  client.setQueryData([WORKOUT, id], found)
  if (found.records_pending) {
    client.setQueryData<Freshness>(FRESHNESS, (held) => ({
      pending: true, stalled: false, why: [], outdated: held?.outdated ?? false, changed: held?.changed ?? '',
    }))
  }
}

/** After a save answered or failed: what it may have changed is asked again (its line, its streams, the list,
 * the calendar and the explored squares may change with the sport; the freshness answer), and the page itself: an error after the
 * server stored the edit (a 500 while it made its answer, or no answer at all) still shows the stored edit
 * (review of 7b, S6). Nothing when the server said no (a 4xx: nothing was stored). Never awaited: the dialog
 * closes as soon as the save answers. */
export function afterSettled(client: QueryClient, id: number, error: unknown): void {
  if (error instanceof ApiError && error.status < 500) return
  for (const queryKey of [FRESHNESS, [WORKOUT, id], [WORKOUT_ROUTE, id], [WORKOUT_CHART, id], [WORKOUTS], [CALENDAR], [EXPLORED]]) {
    void client.invalidateQueries({ queryKey })
  }
}

/** The edit form's save (`afterSave`, `afterSettled`). Its callbacks return nothing, so TanStack waits for none of
 * the calls they start. */
export function saveEditOptions(client: QueryClient, id: number) {
  return {
    mutationFn: (edit: WorkoutEditIn) => saveWorkoutEdit(id, edit),
    onSuccess: (found: WorkoutDetail) => {
      afterSave(client, id, found)
    },
    onSettled: (_found: WorkoutDetail | undefined, error: unknown) => {
      afterSettled(client, id, error)
    },
  }
}

export function useSaveWorkoutEdit(id: number) {
  const client = useQueryClient()
  return useMutation(saveEditOptions(client, id))
}

export function setRecordsChoice(id: number, choice: RecordsChoice): Promise<RecordsChoiceAnswer> {
  return request<RecordsChoiceAnswer>('PUT', `/api/v1/workouts/${id}/records-choice`, { choice })
}

/** After the switch answered: the workout's page, when one is held, shows the new word at once. When the records
 * job waits ("left out" came in or went out), the frame's freshness answer is set to pending first, as after an
 * edit (`afterSave`): the frame then sees pending turn into done and asks every page's data again. */
export function afterChoice(client: QueryClient, answer: RecordsChoiceAnswer): void {
  client.setQueryData<WorkoutDetail>([WORKOUT, answer.workout_id], (held) => held === undefined ? held : {
    ...held, records_choice: answer.records_choice, records_pending: held.records_pending || answer.records_pending,
  })
  if (answer.records_pending) {
    client.setQueryData<Freshness>(FRESHNESS, (held) => ({
      pending: true, stalled: false, why: [], outdated: held?.outdated ?? false, changed: held?.changed ?? '',
    }))
  }
}

/** After the switch answered or failed: what it may have changed is asked again (the workout's page, the check and
 * the records lists, the freshness answer). Nothing when the server said no (a 4xx: nothing was stored). */
export function afterChoiceSettled(client: QueryClient, id: number, error: unknown): void {
  if (error instanceof ApiError && error.status < 500) return
  for (const queryKey of [FRESHNESS, [WORKOUT, id], [RECORDS_CHECK], [RECORDS], [RECORDS_NEW]]) {
    void client.invalidateQueries({ queryKey })
  }
}

/** What the switch sends: the workout and the word. */
export type ChoiceSent = { id: number; choice: RecordsChoice }

/** The switch (`afterChoice`, `afterChoiceSettled`): one per page, for any of its workouts. */
export function choiceOptions(client: QueryClient) {
  return {
    mutationFn: ({ id, choice }: ChoiceSent) => setRecordsChoice(id, choice),
    onSuccess: (answer: RecordsChoiceAnswer) => {
      afterChoice(client, answer)
    },
    onSettled: (_answer: RecordsChoiceAnswer | undefined, error: unknown, sent: ChoiceSent) => {
      afterChoiceSettled(client, sent.id, error)
    },
  }
}

export function useSetRecordsChoice() {
  const client = useQueryClient()
  return useMutation(choiceOptions(client))
}

export function setNotTraining(id: number, notTraining: boolean): Promise<NotTrainingAnswer> {
  return request<NotTrainingAnswer>('PUT', `/api/v1/workouts/${id}/not-training`, { not_training: notTraining })
}

/** After the switch "Not training" answered: the workout's page, when one is held, shows it at once (its load is
 * not counted, or comes with the next answer), and the frame's freshness answer is set to pending first when the
 * numbers wait, as after an edit (`afterSave`). */
export function afterNotTraining(client: QueryClient, answer: NotTrainingAnswer): void {
  client.setQueryData<WorkoutDetail>([WORKOUT, answer.workout_id], (held) => held === undefined ? held : {
    ...held,
    workout: { ...held.workout, not_training: answer.not_training, load_points: null },
    load_method: null,
    load_confidence: null,
    new_squares: null,
    records_pending: held.records_pending || (answer.pending && held.workout.has_file),
  })
  if (answer.pending) {
    client.setQueryData<Freshness>(FRESHNESS, (held) => ({
      pending: true, stalled: false, why: [], outdated: held?.outdated ?? false, changed: held?.changed ?? '',
    }))
  }
}

/** After it answered or failed: every page's numbers may have changed, so all is asked again but the workout's own
 * line and charts, which it leaves as they are. Nothing when the server said no (a 4xx: nothing was stored). */
export function afterNotTrainingSettled(client: QueryClient, error: unknown): void {
  if (error instanceof ApiError && error.status < 500) return
  void client.invalidateQueries({
    predicate: ({ queryKey: [first] }) => first !== WORKOUT_ROUTE && first !== WORKOUT_CHART,
  })
}

/** The switch (`afterNotTraining`, `afterNotTrainingSettled`). */
export function notTrainingOptions(client: QueryClient, id: number) {
  return {
    mutationFn: (notTraining: boolean) => setNotTraining(id, notTraining),
    onSuccess: (answer: NotTrainingAnswer) => {
      afterNotTraining(client, answer)
    },
    onSettled: (_answer: NotTrainingAnswer | undefined, error: unknown) => {
      afterNotTrainingSettled(client, error)
    },
  }
}

export function useSetNotTraining(id: number) {
  const client = useQueryClient()
  return useMutation(notTrainingOptions(client, id))
}
