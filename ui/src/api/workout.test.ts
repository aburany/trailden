import { describe, expect, it } from 'vitest'
import { ROUTE_POLL_MS, routePollInterval, workoutId, type WorkoutRoute } from './workout'

const ROUTE: WorkoutRoute = { state: 'route', outdated: false, indoor: false, box: null, segments: [] }

describe('the workout page\'s address and its route', () => {
  it('asks for a workout only with a whole number from 1 in the address', () => {
    expect(['1', '42', '9007199254740991'].map(workoutId)).toEqual([1, 42, 9007199254740991])
    for (const text of [undefined, '', '0', '-1', '01', '1.5', '1e3', 'abc', ' 7', '9007199254740993',
      '99999999999999999999999999999']) {
      expect(workoutId(text)).toBeNull()
    }
  })

  it('asks for the route again while it is pending, never otherwise', () => {
    expect(routePollInterval({ ...ROUTE, state: 'pending', indoor: null })).toBe(ROUTE_POLL_MS)
    expect(routePollInterval(ROUTE)).toBe(false)
    expect(routePollInterval({ ...ROUTE, state: 'none' })).toBe(false)
    expect(routePollInterval(undefined)).toBe(false)
  })
})
