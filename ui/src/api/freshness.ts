// `GET /api/v1/freshness`: whether what the pages show is up to date (pending, stalled, outdated; design review
// S3). The frame asks it (layout/Frame.tsx): every few seconds while something is pending, else when a page
// changes or the window comes back after a while. When a pending state clears, every other answer the pages hold
// is asked again (their numbers changed).
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { request } from './client'
import type { components } from './openapi'

export type Freshness = components['schemas']['Freshness']

export const FRESHNESS = ['freshness'] as const
export const POLL_PENDING_MS = 5_000 // while the worker has something to do
export const FRESHNESS_STALE_MS = 30_000 // otherwise: asked again at a page change or a focus after this

export function fetchFreshness(): Promise<Freshness> {
  return request<Freshness>('GET', '/api/v1/freshness')
}

/** How often to ask again: often while something is pending (stalled too: the worker may start again), never
 * otherwise (a page change asks when the answer is older than FRESHNESS_STALE_MS). */
export function pollInterval(found: Freshness | undefined): number | false {
  return found?.pending === true ? POLL_PENDING_MS : false
}

/** Whether the pages' data must be asked for again: something was pending, and now nothing is. */
export function cleared(before: boolean | undefined, now: boolean | undefined): boolean {
  return before === true && now === false
}

export const freshnessQuery = {
  queryKey: FRESHNESS,
  queryFn: fetchFreshness,
  staleTime: FRESHNESS_STALE_MS,
  refetchOnWindowFocus: true,
  refetchInterval: (query: { state: { data: Freshness | undefined } }) => pollInterval(query.state.data),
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
