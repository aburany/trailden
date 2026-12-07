// `GET /api/v1/me` and `PUT /api/v1/me/home-zone`, typed from the contract (openapi.ts).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { rememberCsrfToken, request } from './client'
import type { components } from './openapi'

export type Me = components['schemas']['Me']
export type HomeZone = components['schemas']['HomeZone']

export const ME = ['me'] as const

export async function fetchMe(): Promise<Me> {
  const me = await request<Me>('GET', '/api/v1/me')
  rememberCsrfToken(me.csrf_token)
  return me
}

export function useMe() {
  return useQuery({ queryKey: ME, queryFn: fetchMe })
}

export function useSetHomeZone() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (zone: string) =>
      request<HomeZone>('PUT', '/api/v1/me/home-zone', { home_zone: zone } satisfies components['schemas']['HomeZoneIn']),
    onSuccess: () => client.invalidateQueries({ queryKey: ME }),
  })
}
