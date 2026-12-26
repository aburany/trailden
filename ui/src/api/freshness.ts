// `GET /api/v1/freshness`: whether what the pages show is up to date (pending, stalled, outdated; design review
// S3). The frame asks it (layout/Frame.tsx): every few seconds while something is pending (every half minute
// while it is stalled), else when a page changes or the window comes back after a while. When a pending state
// clears, every other answer the pages hold is asked again (their numbers changed).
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
export const FRESHNESS_STALE_MS = 30_000 // otherwise: asked again at a page change or a focus after this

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
 * may start again), never otherwise (a page change asks when the answer is older than FRESHNESS_STALE_MS). */
export function pollInterval(found: Freshness | undefined): number | false {
  if (found?.pending !== true) return false
  return found.stalled ? POLL_STALLED_MS : POLL_PENDING_MS
}

/** Whether the pages' data must be asked for again: something was pending, and now nothing is. */
export function cleared(before: boolean | undefined, now: boolean | undefined): boolean {
  return before === true && now === false
}

/** The frame's query (useFreshness): the one that polls. */
export const freshnessQuery = {
  queryKey: FRESHNESS,
  queryFn: ({ client }: { client: QueryClient }) => fetchFreshness(asPoll(client, FRESHNESS)),
  staleTime: FRESHNESS_STALE_MS,
  refetchOnWindowFocus: true,
  refetchInterval: (query: { state: { data: Freshness | undefined } }) => pollInterval(query.state.data),
}

/** The same answer for a page that reads it (useFreshnessAnswer): the frame's, never a poll of its own. Every
 * observer of a query in TanStack Query keeps its own `refetchInterval` timer, so a page observing the frame's
 * query options would ask again on a timer of its own as well: /freshness two or three times every 5 s while
 * something is pending (review of 7c, C1). A page change or a window focus still asks when the answer is older
 * than FRESHNESS_STALE_MS, once for every observer (TanStack shares the call). */
export const freshnessReadQuery = { ...freshnessQuery, refetchInterval: false as const }

/** The frame's freshness answer, read by a page (not useFreshness: the frame's notice asks the pages for their
 * data again when it clears, once). */
export function useFreshnessAnswer() {
  return useQuery(freshnessReadQuery)
}

export function useFreshness() {
  const client = useQueryClient()
  const query = useQuery(freshnessQuery)
  const pending = query.data?.pending
  const before = useRef<boolean | undefined>(undefined)
  useEffect(() => {
    if (cleared(before.current, pending)) {
      void client.invalidateQueries({ predicate: (found) => found.queryKey[0] !== FRESHNESS[0] })
    }
    before.current = pending
  }, [client, pending])
  return query
}
