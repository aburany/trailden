import { describe, expect, it } from 'vitest'
import { linesText, listText } from './filterText'

describe('a count behind a filter', () => {
  it('the heatmap names the sport and says how many there are in all', () => {
    expect(linesText({ shown: 22, all: 377, sport: 'other', when: 'all years' })).toBe('Only Other: 22 of 377 workouts in all years.')
    expect(linesText({ shown: 1, all: 118, sport: 'run', when: '2026' })).toBe('Only Run: 1 of 118 workouts in 2026.')
    expect(linesText({ shown: 1, all: 1, sport: 'run', when: '2026' })).toBe('Only Run: 1 of 1 workout in 2026.')
    expect(linesText({ shown: 0, all: 1377, sport: 'ski', when: '2026' })).toBe('Only Ski: 0 of 1,377 workouts in 2026.')
  })
  it('the heatmap without a filter says what it said', () => {
    expect(linesText({ shown: 377, all: 377, sport: null, when: 'all years' })).toBe('377 workouts in all years.')
    expect(linesText({ shown: 1, all: 1, sport: null, when: '2026' })).toBe('1 workout in 2026.')
    expect(linesText({ shown: 0, all: 0, sport: null, when: '2026' })).toBe('No outdoor workout with a line in 2026.')
    expect(linesText({ shown: 0, all: 0, sport: 'run', when: 'all years' })).toBe('No outdoor workout with a line yet.')
  })
  it('the list names every choice', () => {
    const none = { sport: null, year: null, name: '' }
    expect(listText({ ...none, total: 1143, all: 1143 })).toBe('1,143 in all, newest first.')
    expect(listText({ ...none, sport: 'run', year: 2026, total: 143, all: 1143 })).toBe('Only Run, 2026: 143 of 1,143, newest first.')
    expect(listText({ ...none, name: 'park', total: 3, all: null })).toBe('Only named “park”: 3, newest first.')
    expect(listText({ ...none, sport: 'ski', name: 'x', total: 0, all: 1143 })).toBe('Only Ski, named “x”: 0 of 1,143.')
  })
})
