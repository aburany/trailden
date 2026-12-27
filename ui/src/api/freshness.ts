// `GET /api/v1/freshness`: whether what the pages show is up to date (pending, stalled, outdated; design review
// S3). The frame asks it (layout/Frame.tsx): every few seconds while something is pending (every half minute
// while it is stalled), else once a minute, and each time the window comes back; never while the page is hidden.
//
// **The answer's `changed` is a word that differs once anything he sees has changed** (web/README.md,
// "Freshness"): a new workout of his hourly sync, a name, a weight, a day that began. Then every other answer the
// pages hold is asked again, in place: no reload, no jump, and an open form keeps its text. The same when a
// pending state clears (review report B, B1: an open page never saw a new workout).
//
// Asking again for an answer the page already shows is a poll: a background call (client.ts), so a server that
// can't be reached for a moment never reloads the page; the last answer stays and the next tick asks again
// (review of 7b, M2).
import { useQuery, useQueryClient, type QueryClient, type QueryKey } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { request, type RequestOptions } from './client'
import type { components } from './openapi'

export type Freshness = components['schemas']['Freshness']

export const FRESHNESS = ['freshness'] as const
export const POLL_PENDING_MS = 5_000 // while the worker has something to do
// While it is stalled: nothing works on it, so the answer changes only when the worker starts again or a job is
// queued (an update, the status page's recompute), minutes away, not seconds. Half a minute still shows a worker
// that came back soon enough, and a stuck worker over an evening costs a sixth of the calls.
export const POLL_STALLED_MS = 30_000
export const POLL_QUIET_MS = 60_000 // while nothing is pending: his sync brings a workout at any time
export const FRESHNESS_STALE_MS = 30_000 // asked again at a page change after this
// While the worker works, the word moves with every row it writes: the pages ask at most this often then, and once
// more when it is done.
export const REFRESH_PENDING_MS = 30_000

/** A query's `meta` with this true: too big to be asked again every half minute while something is pending (the
 * heatmap's "All years"). It has a slower pace of its own, and is asked with the others when nothing is pending. */
export const BIG = 'big'

/** A call that asks again for an answer the query already holds (the page shows it): a poll, made in the
 * background (an unreachable server never reloads the page for it). A query's first answer is the page's own
 * call. */
export function asPoll(client: QueryClient, key: QueryKey): RequestOptions {
  return { background: client.getQueryData(key) !== undefined }
}

/** A page's question (a query function): `GET path`, in the background when the page shows an answer already. Every
 * page's data is asked through this (page fixes, C4; a test names them all): when a recompute ends the frame asks
 * for all of it again, and a server that can't be reached at that moment must not reload the page, nor lose what
 * is typed in an open form. The page keeps its answer and says that the refresh failed (`RefreshProblem`). */
export function ask<T>(path: string) {
  return ({ client, queryKey }: { client: QueryClient; queryKey: QueryKey }): Promise<T> =>
    request<T>('GET', path, undefined, asPoll(client, queryKey))
}

/** A question beside a page that stands without its answer (Home's threshold suggestions): in the background from the
 * first one on, so a server that can't be reached never reloads the page for it. */
export function askBeside<T>(path: string) {
  return (): Promise<T> => request<T>('GET', path, undefined, { background: true })
}

export function fetchFreshness(options: RequestOptions = {}): Promise<Freshness> {
  return request<Freshness>('GET', '/api/v1/freshness', undefined, options)
}

/** How often to ask again: often while something is pending, every half minute while it is stalled (the worker
 * may start again), else once a minute. Not before the first answer: that one is the page's own question. */
export function pollInterval(found: Freshness | undefined): number | false {
  if (found === undefined) return false
  if (!found.pending) return POLL_QUIET_MS
  return found.stalled ? POLL_STALLED_MS : POLL_PENDING_MS
}

/** Whether something that was on (pending, a run) has ended. */
export function cleared(before: boolean | undefined, now: boolean | undefined): boolean {
  return before === true && now === false
}

/** What the pages' data was asked for with: the word at that moment, and whether something was pending. */
export type Asked = { changed: string; pending: boolean; at: number }

/** Whether the pages' data must be asked for again, `asked` being the last time it was: something was pending and
 * now nothing is, or the word differs (while something is pending: at most every `REFRESH_PENDING_MS`). */
export function mustAsk(asked: Asked, found: Freshness, now: number): boolean {
  if (cleared(asked.pending, found.pending)) return true
  return found.changed !== asked.changed && (!found.pending || now - asked.at >= REFRESH_PENDING_MS)
}

/** Whether a query is asked again with the pages' data: every one but freshness itself, and while something is
 * pending no big one. */
export function askedAgain(query: { queryKey: QueryKey; meta?: Record<string, unknown> }, pending: boolean): boolean {
  return query.queryKey[0] !== FRESHNESS[0] && !(pending && query.meta?.[BIG] === true)
}

/** The frame's query (useFreshness): the one that polls. */
export const freshnessQuery = {
  queryKey: FRESHNESS,
  queryFn: ({ client }: { client: QueryClient }) => fetchFreshness(asPoll(client, FRESHNESS)),
  staleTime: FRESHNESS_STALE_MS,
  refetchOnWindowFocus: 'always' as const, // he comes back: whatever its age
  refetchInterval: (query: { state: { data: Freshness | undefined } }) => pollInterval(query.state.data),
}

/** The same answer for a page that reads it (useFreshnessAnswer): the frame's, never a poll of its own. Every
 * observer of a query in TanStack Query keeps its own `refetchInterval` timer, so a page observing the frame's
 * query options would ask again on a timer of its own as well: /freshness two or three times every 5 s while
 * something is pending (review of 7c, C1). A page change (once the answer is older than FRESHNESS_STALE_MS) and a
 * window focus still ask, once for every observer (TanStack shares the call). */
export const freshnessReadQuery = { ...freshnessQuery, refetchInterval: false as const }

/** The frame's freshness answer, read by a page (not useFreshness: the frame's notice asks the pages for their
 * data again when it changed, once). */
export function useFreshnessAnswer() {
  return useQuery(freshnessReadQuery)
}

export function useFreshness() {
  const client = useQueryClient()
  const query = useQuery(freshnessQuery)
  const { data } = query
  const asked = useRef<Asked | null>(null) // null: the first answer, as the page's own questions go out
  useEffect(() => {
    if (data === undefined) return
    const now = Date.now()
    if (asked.current !== null && !mustAsk(asked.current, data, now)) {
      asked.current.pending = data.pending
      return
    }
    if (asked.current !== null) {
      void client.invalidateQueries({ predicate: (found) => askedAgain(found, data.pending) })
    }
    asked.current = { changed: data.changed, pending: data.pending, at: now }
  }, [client, data])
  return query
}
