// The Withings part of the Settings page: `GET /api/v1/withings` and its three buttons. While a fetch runs (or was
// asked for) the state is asked again every few seconds, in the background; when it ends the weights and the nights are
// asked again.
import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { ApiError, request } from './client'
import { ask } from './freshness'
import type { components } from './openapi'
import { HEALTH } from './health'
import { SLEEP } from './sleep'
import { WEIGHT } from './weight'

export type Withings = components['schemas']['Withings']
export type WithingsCounts = components['schemas']['WithingsCounts']
/** After a disconnect also: does Withings know. */
export type WithingsAfter = Withings & Partial<components['schemas']['WithingsDisconnected']>

export const WITHINGS = 'withings'
export const POLL_RUNNING_MS = 3_000

export function runningInterval(found: Withings | undefined): number | false {
  return found?.running === true ? POLL_RUNNING_MS : false
}

export const withingsQuery = {
  queryKey: [WITHINGS],
  queryFn: ask<Withings>('/api/v1/withings'),
  refetchInterval: (query: { state: { data: Withings | undefined } }) => runningInterval(query.state.data),
}

/** What Withings brought is asked for again. */
function measuredAgain(client: QueryClient): void {
  for (const key of [WEIGHT, SLEEP, HEALTH]) void client.invalidateQueries({ queryKey: [key] })
}

export function useWithings() {
  const client = useQueryClient()
  const query = useQuery(withingsQuery)
  const running = query.data?.running
  const before = useRef<boolean | undefined>(undefined)
  useEffect(() => {
    if (before.current === true && running === false) measuredAgain(client)
    before.current = running
  }, [client, running])
  return query
}

const SIGN_IN = 'https://account.withings.com/'

/** The address at Withings to go to. Anything else than Withings' own sign-in page is refused. */
export async function askSignIn(): Promise<string> {
  const { url } = await request<components['schemas']['WithingsConnect']>('POST', '/api/v1/withings/connect', {})
  if (!url.startsWith(SIGN_IN)) throw new Error('not the sign-in page of Withings')
  return url
}

export function useConnect() {
  return useMutation({ mutationFn: askSignIn, onSuccess: (url: string) => { window.location.assign(url) } })
}

export type LinkChange = { kind: 'run' } | { kind: 'disconnect'; keepWeights: boolean }

export function sendLink(change: LinkChange): Promise<WithingsAfter> {
  if (change.kind === 'run') return request('POST', '/api/v1/withings/run', {})
  return request('POST', '/api/v1/withings/disconnect',
    { keep_weights: change.keepWeights } satisfies components['schemas']['WithingsDisconnectIn'])
}

export function linkOptions(client: QueryClient) {
  return {
    mutationFn: sendLink,
    onSuccess: (found: Withings, change: LinkChange) => {
      client.setQueryData([WITHINGS], found)
      if (change.kind === 'disconnect') measuredAgain(client)
    },
    // A refusal says that the page shows something that is no longer so.
    onError: (error: unknown) => {
      if (error instanceof ApiError) void client.invalidateQueries({ queryKey: [WITHINGS] })
    },
  }
}

export function useLinkChange() {
  const client = useQueryClient()
  return useMutation(linkOptions(client))
}
