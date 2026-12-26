// The Garmin sync (page Settings): `GET /api/v1/garmin-sync`, its switch (`PUT`) and "Sync now" (`POST
// garmin-sync/run`). The worker does the sync, never these calls: while one is asked for or runs, the state is asked
// again every few seconds, and when it ends every other page's data is asked again (workouts may have come).
// Typed from the contract (openapi.ts).
import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { request } from './client'
import { ask, cleared } from './freshness'
import type { components } from './openapi'

export type GarminSync = components['schemas']['GarminSync']
export type GarminSyncResult = components['schemas']['GarminSyncResult']
export type GarminSyncReason = components['schemas']['GarminSyncReason']
export type GarminSyncMissed = components['schemas']['GarminSyncMissed']

export const GARMIN_SYNC = 'garmin-sync'
export const POLL_BUSY_MS = 3_000
export const POLL_DUE_MS = 10_000 // the next run is due: the worker looks every five minutes
export const POLL_ON_MS = 60_000 // while it is on: the page left open shows the next run too

/** Whether a run is on, or asked for and about to begin. */
export function busy(found: GarminSync | undefined): boolean {
  return found?.enabled === true && (found.running || found.asked)
}

/** Whether the next run may begin at any moment (just turned on, or its hour has come). */
export function due(found: GarminSync, now = Date.now()): boolean {
  if (!found.enabled || busy(found) || found.result === 'no_key') return false
  return found.next_run === null || Date.parse(found.next_run) <= now
}

export function syncInterval(found: GarminSync | undefined, now = Date.now()): number | false {
  if (found?.enabled !== true) return false
  return busy(found) ? POLL_BUSY_MS : due(found, now) ? POLL_DUE_MS : POLL_ON_MS
}

export const garminSyncQuery = {
  queryKey: [GARMIN_SYNC],
  queryFn: ask<GarminSync>('/api/v1/garmin-sync'),
  refetchInterval: (query: { state: { data: GarminSync | undefined } }) => syncInterval(query.state.data),
}

/** A run ended: what the other pages hold may be old. */
export function askTheRest(client: QueryClient): void {
  void client.invalidateQueries({ predicate: (found) => found.queryKey[0] !== GARMIN_SYNC })
}

/** Whether a run ended between two answers: it was busy, or the last run is another one. */
export function ended(before: GarminSync | undefined, now: GarminSync | undefined): boolean {
  if (before === undefined || now === undefined) return false
  return cleared(busy(before), busy(now)) || (!busy(now) && before.last_run !== now.last_run)
}

export function useGarminSync() {
  const client = useQueryClient()
  const query = useQuery(garminSyncQuery)
  const before = useRef<GarminSync | undefined>(undefined)
  useEffect(() => {
    if (ended(before.current, query.data)) askTheRest(client)
    before.current = query.data
  }, [client, query.data])
  return query
}

export type SyncChange = 'on' | 'off' | 'now'

export function sendSyncChange(change: SyncChange): Promise<GarminSync> {
  if (change === 'now') return request<GarminSync>('POST', '/api/v1/garmin-sync/run')
  return request<GarminSync>('PUT', '/api/v1/garmin-sync', { enabled: change === 'on' })
}

export function syncChangeOptions(client: QueryClient) {
  return {
    mutationFn: sendSyncChange,
    onSuccess: (found: GarminSync) => {
      client.setQueryData([GARMIN_SYNC], found)
    },
    // A refusal says that the page shows something that is no longer so: it is asked again.
    onError: () => {
      void client.invalidateQueries({ queryKey: [GARMIN_SYNC] })
    },
  }
}

export function useSyncChange() {
  const client = useQueryClient()
  return useMutation(syncChangeOptions(client))
}
