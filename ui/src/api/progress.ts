// The page "Progress": `GET /api/v1/progress`, per sport one sentence, the level over the years, the comparisons with
// their reasons, and what the numbers can't see. The sentences are the server's. Typed from the contract (openapi.ts).
import { useQuery } from '@tanstack/react-query'
import { ask } from './freshness'
import type { components } from './openapi'

export type ProgressAnswer = components['schemas']['Progress']
export type ProgressSport = components['schemas']['ProgressSport']
export type ProgressComparison = components['schemas']['ProgressComparison']
export type ProgressLine = components['schemas']['ProgressLine']

export const PROGRESS = 'progress'

export const progressQuery = { queryKey: [PROGRESS], queryFn: ask<ProgressAnswer>('/api/v1/progress') }

export function useProgress() {
  return useQuery(progressQuery)
}
