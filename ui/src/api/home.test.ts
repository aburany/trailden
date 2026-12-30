import { QueryClient } from '@tanstack/react-query'
import { describe, expect, it } from 'vitest'
import { ApiError, ServerUnreachable } from './client'
import { HOME, afterCard, cardOptions, type HomeAnswer, type HomeCards } from './home'

const CARDS = {
  cards: [{ key: 'swim' }, { key: 'weight' }],
  choices: [{ key: 'run', shown: false }, { key: 'swim', shown: true }, { key: 'weight', shown: true }],
  suggestion: { key: 'swim', show: false, count: 0, of_weeks: 6 },
} as unknown as HomeCards

function holding(): QueryClient {
  const client = new QueryClient()
  client.setQueryData([HOME], { today: '2026-04-30', cards: CARDS } as HomeAnswer)
  return client
}
const cards = (client: QueryClient) => client.getQueryData<HomeAnswer>([HOME])?.cards

describe('what he says about a card', () => {
  it('shows in Home at once', () => {
    const client = holding()
    afterCard(client, { key: 'swim', shown: false })
    expect(cards(client)).toEqual({
      cards: [{ key: 'weight' }],
      choices: [{ key: 'run', shown: false }, { key: 'swim', shown: false }, { key: 'weight', shown: true }], suggestion: null })
    // A new card's numbers come with Home's next answer; the suggestion is of another card and stays.
    const other = holding()
    afterCard(other, { key: 'run', shown: true })
    expect(cards(other)?.choices[0]).toEqual({ key: 'run', shown: true })
    expect(cards(other)?.cards).toEqual(CARDS.cards)
    expect(cards(other)?.suggestion).toEqual(CARDS.suggestion)
    const empty = new QueryClient()
    afterCard(empty, { key: 'run', shown: true })
    expect(empty.getQueryData([HOME])).toBeUndefined()
  })

  it('asks Home again, also when a failure may have stored it, not when the server said no', () => {
    for (const [error, again] of [[null, true], [new ServerUnreachable('no answer'), true], [new ApiError(500, 'internal_error'), true],
      [new ApiError(404, 'not_found'), false]] as const) {
      const client = holding()
      cardOptions(client).onSettled(undefined, error)
      expect(client.getQueryState([HOME])?.isInvalidated).toBe(again)
    }
  })
})
