// The page "Health": `GET /api/v1/health` (the heart health score and its eight parts, now and a year ago, Fitness, and
// everything he typed in), and the two changes: one value typed in, and one removed. Each answers the page's data,
// which replaces what is shown at once. Typed from the contract (openapi.ts).
import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { ApiError, request } from './client'
import { ask } from './freshness'
import type { components } from './openapi'

export type Health = components['schemas']['Health']
export type HealthSide = components['schemas']['HealthSide']
export type HealthEntry = components['schemas']['HealthEntry']
export type HealthEntryIn = components['schemas']['HealthEntryIn']
export type HealthKind = components['schemas']['HealthKind']

export const HEALTH = 'health'

export const healthQuery = { queryKey: [HEALTH], queryFn: ask<Health>('/api/v1/health') }

export function useHealth() {
  return useQuery(healthQuery)
}

export type HealthChange = { kind: 'type'; sent: HealthEntryIn } | { kind: 'remove'; id: number }

export function sendHealth(change: HealthChange): Promise<Health> {
  return change.kind === 'type' ? request('POST', '/api/v1/health/entries', change.sent)
    : request('DELETE', `/api/v1/health/entries/${change.id}`)
}

export function healthOptions(client: QueryClient) {
  return {
    mutationFn: sendHealth,
    onSuccess: (found: Health) => { client.setQueryData([HEALTH], found) },
    // Refused as gone, or for want of a key, or no answer at all: what is stored is asked again.
    onError: (error: unknown) => {
      if (!(error instanceof ApiError && error.status === 422)) void client.invalidateQueries({ queryKey: [HEALTH] })
    },
  }
}

export function useHealthChange() {
  const client = useQueryClient()
  return useMutation(healthOptions(client))
}
