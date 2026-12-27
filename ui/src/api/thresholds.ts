// The page "Thresholds": `GET /api/v1/thresholds` (every value in force, and its history), `thresholds/offers` (what
// is suggested now, `open`; what his past would have suggested, `steps`: asked apart, it reads every workout's
// curves), and the changes: values typed in, one suggestion accepted or put off, one value taken back. Typed from
// the contract (openapi.ts).
//
// Every change answers the page's values, which replace the ones shown at once. The load, fitness and form are then
// worked out again by the worker: the freshness answer is set to pending first (as after an edit, `afterSave` in
// workout.ts), so the frame says "updating" and asks every page's data again when it is done.
import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { ApiError, request } from './client'
import { FRESHNESS, POLL_STALLED_MS, ask, askBeside, type Freshness } from './freshness'
import type { components } from './openapi'

export type Thresholds = components['schemas']['Thresholds']
export type ThresholdValues = components['schemas']['ThresholdValues']
export type ThresholdStored = components['schemas']['ThresholdStored']
export type ThresholdInForce = components['schemas']['ThresholdInForce']
export type ThresholdKey = components['schemas']['ThresholdKey']
export type ThresholdValuesIn = components['schemas']['ThresholdValuesIn']
export type ThresholdOffer = components['schemas']['ThresholdOffer']
export type ThresholdOfferList = components['schemas']['ThresholdOfferList']
export type ThresholdOfferRef = components['schemas']['ThresholdOfferRef']
export type ThresholdOffers = components['schemas']['ThresholdOffers']
export type ThresholdEvidence = components['schemas']['ThresholdEvidence']
export type ThresholdWarning = components['schemas']['ThresholdWarning']

export const THRESHOLDS = 'thresholds'
export const THRESHOLD_OFFERS = 'threshold-offers'

export const thresholdsQuery = { queryKey: [THRESHOLDS], queryFn: ask<Thresholds>('/api/v1/thresholds') }

/** How often a list of suggestions is asked again: every half minute while the app still reads the files for the
 * resting heart rate his watch saved (after the update that brought it), else never. */
export function offersPollInterval(found: ThresholdOfferList | undefined): number | false {
  return found?.resting_hr_files === 'reading' ? POLL_STALLED_MS : false
}

export function thresholdOffersQuery(offers: ThresholdOffers) {
  return {
    queryKey: [THRESHOLD_OFFERS, offers],
    queryFn: ask<ThresholdOfferList>(`/api/v1/thresholds/offers?${new URLSearchParams({ offers })}`),
  }
}

export function useThresholds() {
  return useQuery(thresholdsQuery)
}

export function useThresholdOffers(offers: ThresholdOffers) {
  return useQuery({
    ...thresholdOffersQuery(offers),
    refetchInterval: (query: { state: { data: ThresholdOfferList | undefined } }) => offersPollInterval(query.state.data),
  })
}

/** The open suggestions, for Home's note: asked once Home shows its answer (`enabled`), beside the page. The
 * Thresholds page holds the same answer. */
export function useOpenOffersBeside(enabled: boolean) {
  return useQuery({
    queryKey: [THRESHOLD_OFFERS, 'open'], enabled, retry: false,
    queryFn: askBeside<ThresholdOfferList>('/api/v1/thresholds/offers?offers=open'),
  })
}

/** A change of the thresholds. Accept: one suggestion, or a threshold heart rate with the max it needs. */
// Remove: with the value he saw, so that a value typed for that day in another tab is not the one that goes.
export type ThresholdChange =
  | { kind: 'set'; sent: ThresholdValuesIn }
  | { kind: 'remove'; id: number; value: number }
  | { kind: 'accept'; offers: ThresholdOffers; accept: ThresholdOfferRef[] }
  | { kind: 'dismiss'; offers: ThresholdOffers; dismiss: ThresholdOfferRef }

/** The name of a suggestion, as the server takes it back: its three values, nothing else. */
export function refOf({ key, made_at, value }: ThresholdOfferRef): ThresholdOfferRef {
  return { key, made_at, value }
}

/** Send a change. The page's new values, or nothing for one that changes none (a suggestion put off). */
export function sendChange(change: ThresholdChange): Promise<Thresholds | undefined> {
  if (change.kind === 'set') return request('POST', '/api/v1/thresholds/entries', change.sent)
  if (change.kind === 'remove') return request('POST', '/api/v1/thresholds/remove', { id: change.id, value: change.value })
  if (change.kind === 'accept') {
    return request('POST', '/api/v1/thresholds/accept', { offers: change.offers, accept: change.accept.map(refOf) })
  }
  return request('POST', '/api/v1/thresholds/dismiss', { offers: change.offers, dismiss: refOf(change.dismiss) })
}

export function afterChange(client: QueryClient, found: Thresholds | undefined): void {
  if (found === undefined) return // put off: no value and no load changes
  client.setQueryData([THRESHOLDS], found)
  client.setQueryData<Freshness>(FRESHNESS, (held) => ({
    pending: true, stalled: false, why: [], outdated: held?.outdated ?? false, changed: held?.changed ?? '',
  }))
}

/** After a change answered or failed: what it may have changed is asked again. A refusal of what was typed (422)
 * or a busy athlete stored nothing: nothing is asked. Any other refusal says that the page shows something that is
 * no longer so (a suggestion or a value that is gone): the page is asked again. */
export function afterChangeSettled(client: QueryClient, error: unknown): void {
  if (error instanceof ApiError && (error.status === 422 || error.code === 'busy')) return
  for (const queryKey of [FRESHNESS, [THRESHOLDS], [THRESHOLD_OFFERS]]) void client.invalidateQueries({ queryKey })
}

export function changeOptions(client: QueryClient) {
  return {
    mutationFn: sendChange,
    onSuccess: (found: Thresholds | undefined) => {
      afterChange(client, found)
    },
    onSettled: (_found: Thresholds | undefined, error: unknown) => {
      afterChangeSettled(client, error)
    },
  }
}

export function useThresholdChange() {
  const client = useQueryClient()
  return useMutation(changeOptions(client))
}
