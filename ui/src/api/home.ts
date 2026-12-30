// Home's one question, `GET /api/v1/home`: this week next to the usual one, fitness, the latest workouts, the records
// and milestones of the last 30 days, the streak with four weeks of days, and how many records need a look. Typed from the contract
// (openapi.ts). Asked again when the window comes back: a tab left open overnight must not show yesterday.
//
// The cards he chose are in the same answer (`cards`). Two calls change them: a card on or off, and "Not now" to a
// suggestion. Both may be sent twice. What is sure shows at once (`afterCard`), and Home is asked again for the rest: a
// new card's numbers.
import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { ApiError, request } from './client'
import { ask } from './freshness'
import type { components } from './openapi'
import { nightInterval } from './sleep'

export type HomeAnswer = components['schemas']['Home']
export type HomeWeek = components['schemas']['HomeWeek']
export type HomeRecord = components['schemas']['HomeRecord']
export type HomeRecordWorkout = components['schemas']['HomeRecordWorkout']
export type HomeProgress = components['schemas']['HomeProgress']
export type HomeMilestone = components['schemas']['HomeMilestone']
export type HomeDay = components['schemas']['HomeDay']
export type HomeCards = components['schemas']['HomeCards']
export type HomeCard = components['schemas']['HomeCard']
export type HomeCardKey = components['schemas']['HomeCardKey']
export type HomeCardChoice = components['schemas']['HomeCardChoice']
export type HomeSportCard = components['schemas']['HomeSportCard']
export type HomeWeightCard = components['schemas']['HomeWeightCard']
export type HomeSuggestion = components['schemas']['HomeSuggestion']

export const HOME = 'home'

export const homeQuery = {
  queryKey: [HOME], queryFn: ask<HomeAnswer>('/api/v1/home'), refetchOnWindowFocus: true,
  // While a fetch runs that may bring last night (api/sleep.ts).
  refetchInterval: (held: { state: { data: HomeAnswer | undefined } }) => nightInterval(held.state.data?.sleep),
}

export function useHome() {
  return useQuery(homeQuery)
}

/** What he says about a card: show it, hide it, or nothing more about it for now. */
export type CardSaid = { key: HomeCardKey; say: 'show' | 'hide' | 'not-now' }

export function sayOfCard({ key, say }: CardSaid): Promise<HomeCardChoice> {
  return say === 'not-now' ? request<HomeCardChoice>('POST', `/api/v1/home/suggestions/${key}/not-now`)
    : request<HomeCardChoice>('PUT', `/api/v1/home/cards/${key}`, { shown: say === 'show' })
}

/** The answer in the Home the page holds: the switch, a hidden card gone, and no word more about this card. */
export function afterCard(client: QueryClient, answer: HomeCardChoice): void {
  client.setQueryData<HomeAnswer>([HOME], (held) => held === undefined ? held : {
    ...held,
    cards: {
      cards: held.cards.cards.filter((card) => answer.shown || card.key !== answer.key),
      choices: held.cards.choices.map((choice) => choice.key === answer.key ? answer : choice),
      suggestion: held.cards.suggestion?.key === answer.key ? null : held.cards.suggestion,
    },
  })
}

/** Home is asked again after an answer, and after a failure that may have stored it all the same. Never awaited. */
export function cardOptions(client: QueryClient) {
  return {
    mutationFn: sayOfCard,
    onSuccess: (answer: HomeCardChoice) => { afterCard(client, answer) },
    onSettled: (_answer: HomeCardChoice | undefined, error: unknown) => {
      if (!(error instanceof ApiError && error.status < 500)) void client.invalidateQueries({ queryKey: [HOME] })
    },
  }
}

export function useSayOfCard() {
  const client = useQueryClient()
  return useMutation(cardOptions(client))
}
