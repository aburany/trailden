// The page "Weight": `GET /api/v1/weight` (one weight a day, the smoothed line, the changes), and the two changes: a
// weight typed in for a day (it takes the place of the one typed in before), and one removed. Each answers the
// page's data, which replaces what is shown at once. Typed from the contract (openapi.ts).
import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import type { Day } from '../format/units'
import { ApiError, request } from './client'
import { ask } from './freshness'
import type { components } from './openapi'

export type Weight = components['schemas']['Weight']
export type WeightChange = components['schemas']['WeightChange']

export const WEIGHT = 'weight'

export const weightQuery = { queryKey: [WEIGHT], queryFn: ask<Weight>('/api/v1/weight') }

export function useWeight() {
  return useQuery(weightQuery)
}

export type TypedChange = { kind: 'type'; day: Day; kilograms: number } | { kind: 'remove'; day: Day }

export function sendTyped(change: TypedChange): Promise<Weight> {
  if (change.kind === 'type') {
    return request('PUT', '/api/v1/weight/typed',
      { day: change.day, kilograms: change.kilograms } satisfies components['schemas']['WeightIn'])
  }
  return request('DELETE', `/api/v1/weight/typed?${new URLSearchParams({ day: change.day })}`)
}

export function typedOptions(client: QueryClient) {
  return {
    mutationFn: sendTyped,
    onSuccess: (found: Weight) => { client.setQueryData([WEIGHT], found) },
    // Refused as gone (removed in another tab), or no answer at all: what is stored is asked again.
    onError: (error: unknown) => {
      if (!(error instanceof ApiError && error.status === 422)) void client.invalidateQueries({ queryKey: [WEIGHT] })
    },
  }
}

export function useTypedWeight() {
  const client = useQueryClient()
  return useMutation(typedOptions(client))
}
