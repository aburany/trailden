// `GET /api/v1/me` and `PUT /api/v1/me/home-zone`, typed from the contract (openapi.ts).
import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { rememberCsrfToken, request } from './client'
import { FRESHNESS, ask } from './freshness'
import type { components } from './openapi'

export type Me = components['schemas']['Me']
export type HomeZone = components['schemas']['HomeZone']

export const ME = ['me'] as const

// Every page asks for `me`; within this time a page change uses the answer it has (no call). Short, because
// `me` carries the server's `today`: at midnight the page must not go on showing yesterday for long. A tab left
// open asks again at its next page change.
export const ME_STALE_MS = 30_000

export async function fetchMe({ client }: { client: QueryClient }): Promise<Me> {
  const me = await ask<Me>('/api/v1/me')({ client, queryKey: ME })
  rememberCsrfToken(me.csrf_token)
  return me
}

export const meQuery = { queryKey: ME, queryFn: fetchMe, staleTime: ME_STALE_MS }

export function useMe() {
  return useQuery(meQuery)
}

export function useSetHomeZone() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (zone: string) =>
      request<HomeZone>('PUT', '/api/v1/me/home-zone', { home_zone: zone } satisfies components['schemas']['HomeZoneIn']),
    // A new zone can move days: `me`'s today, and the rows the server marks for the worker (freshness).
    onSuccess: () => Promise.all([client.invalidateQueries({ queryKey: ME }),
      client.invalidateQueries({ queryKey: FRESHNESS })]),
  })
}
