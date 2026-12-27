// The workout list's and the calendar's addresses (page fixes, S5): one year or every year and the page, read and
// written back; the calendar's choices of years.
import { describe, expect, it } from 'vitest'
import openapi from '../../../web/openapi.json'
import { MAX_PAGE, NAME_MAX, PAGE_SIZE, WHOLE_LIST, calendarYears, lastPage, listHref, listView, monthOf, workoutsCall } from './workouts'

const view = (query: string) => listView(new URLSearchParams(query))

describe('the list\'s address', () => {
  it('reads the year and the page, and anything else as every year\'s first page', () => {
    expect(view('')).toEqual(WHOLE_LIST)
    expect(view('page=3&year=2025')).toEqual({ ...WHOLE_LIST, year: 2025, page: 3 })
    for (const wrong of ['page=0', 'page=-1', 'page=1.5', 'page=abc', 'page=01', `page=${MAX_PAGE + 1}`, 'year=1899',
      'year=9999', 'year=25', 'year=2025.0', 'year=MARKER', 'year=all']) {
      expect(view(wrong)).toEqual(WHOLE_LIST)
    }
    expect([view('year=1900').year, view('year=9998').year]).toEqual([1900, 9998])
  })

  it('writes absolute addresses, the defaults left out, that read back the same', () => {
    expect(listHref({ ...WHOLE_LIST, year: null, page: 1 })).toBe('/workouts')
    expect(listHref({ ...WHOLE_LIST, year: null, page: 2 })).toBe('/workouts?page=2')
    expect(listHref({ ...WHOLE_LIST, year: 2025, page: 1 })).toBe('/workouts?year=2025')
    expect(view(new URL(listHref({ ...WHOLE_LIST, year: 2025, page: 4 }), 'https://example.invalid').search)).toEqual({ ...WHOLE_LIST, year: 2025, page: 4 })
  })

  it('asks the server for the page of the year, within the server\'s bounds', () => {
    expect(workoutsCall({ ...WHOLE_LIST, year: null, page: 1 })).toBe(`/api/v1/workouts?offset=0&limit=${PAGE_SIZE}`)
    expect(workoutsCall({ ...WHOLE_LIST, year: 2025, page: 3 })).toBe(`/api/v1/workouts?offset=${2 * PAGE_SIZE}&limit=${PAGE_SIZE}&year=2025`)
    const offset = openapi.paths['/api/v1/workouts'].get.parameters.find((p) => p.name === 'offset')
    expect((MAX_PAGE - 1) * PAGE_SIZE).toBeLessThanOrEqual((offset?.schema as { maximum: number }).maximum)
  })

  it('reads and writes a sport and the words of a search (report B, B7)', () => {
    const found = view('sport=walk_hike&name=%20%C5%90szi%20k%C3%B6r%20&year=2025')
    expect(found).toEqual({ year: 2025, sport: 'walk_hike', name: 'Őszi kör', page: 1 })
    expect(view(new URL(listHref({ ...found, page: 2 }), 'https://example.invalid').search)).toEqual({ ...found, page: 2 })
    expect(workoutsCall({ ...WHOLE_LIST, sport: 'run', name: 'a&b=c' })).toBe(`/api/v1/workouts?offset=0&limit=${PAGE_SIZE}&sport=run&name=a%26b%3Dc`)
    for (const wrong of ['sport=dance', 'sport=', 'sport=toString', 'name=%20%20']) expect(view(wrong)).toEqual(WHOLE_LIST)
    expect(view(`name=${'x'.repeat(500)}`).name).toHaveLength(NAME_MAX)
    const taken = openapi.paths['/api/v1/workouts'].get.parameters.find((p) => p.name === 'name')
    expect((taken?.schema as { maxLength: number }).maxLength).toBe(NAME_MAX)
  })

  it('knows the last page', () => {
    expect([0, 1, PAGE_SIZE, PAGE_SIZE + 1, 891].map(lastPage)).toEqual([1, 1, 1, 2, 36])
  })
})

describe('the calendar\'s choices', () => {
  it('are every year from the first workout\'s to today\'s, newest first, and the one shown', () => {
    expect(calendarYears('2024-05-06', '2026-01-02', '2026-01-02', '2026-01')).toEqual([2026, 2025, 2024])
    expect(calendarYears('2024-05-06', '2026-01-01', '2025-12-31', '2025-12')).toEqual([2026, 2025, 2024]) // a trip east
    expect(calendarYears('2024-05-06', '2024-12-31', '2025-01-02', '2019-03')).toEqual([2025, 2024, 2019])
    expect(calendarYears(null, null, '2026-01-02', '2026-01')).toEqual([2026]) // no workouts yet
  })
  it('are a month of the server\'s shape', () => {
    expect([monthOf(2025, 3), monthOf(2025, 12)]).toEqual(['2025-03', '2025-12'])
  })
})
