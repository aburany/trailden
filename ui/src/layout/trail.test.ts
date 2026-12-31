// Where the back link leads, where a step leaves the page, and the browser tab's title (review report B, B6 and B21).
import { describe, expect, it } from 'vitest'
import { titleOf } from './titles'
import { addressOf, backTo, landingOf, type Place } from './trail'

const at = (pathname: string, search = '', hash = ''): Place => ({ key: 'k', pathname, search, hash })

describe('the back link', () => {
  it('leads to the page he came from, as it was, and says its name', () => {
    expect(backTo('/workouts?year=2025&sport=run&page=2', '/workouts'))
      .toEqual({ href: '/workouts?year=2025&sport=run&page=2', label: 'Workouts', back: true })
    expect(backTo('/calendar?month=2026-03', '/workouts')).toMatchObject({ href: '/calendar?month=2026-03', label: 'Calendar' })
    expect(backTo('/records?sport=swim', '/workouts')).toMatchObject({ label: 'Records' })
    expect(backTo('/', '/workouts')).toMatchObject({ label: 'Home' })
  })

  it('leads to the list when the page was opened directly', () => {
    expect(backTo(null, '/workouts')).toEqual({ href: '/workouts', label: 'Workouts', back: false })
  })

  it('keeps the address, never the part of a page', () => {
    expect(addressOf(at('/records', '?sport=swim', '#check'))).toBe('/records?sport=swim')
  })
})

describe('where a step leaves the page', () => {
  it('is where it was, on the way back', () => {
    expect(landingOf('POP', at('/workouts/7'), at('/workouts'), 1840)).toEqual({ at: 1840 })
    expect(landingOf('POP', at('/workouts/7'), at('/workouts'), undefined)).toEqual({ at: 0 })
  })

  it('is the top of another page, and of another page of the list', () => {
    expect(landingOf('PUSH', at('/workouts'), at('/workouts/7'), undefined)).toEqual({ at: 0 })
    expect(landingOf('PUSH', at('/workouts'), at('/workouts', '?page=2'), undefined)).toEqual({ at: 0 })
    expect(landingOf('PUSH', at('/'), at('/records', '', '#check'), undefined)).toEqual({ part: 'check' })
  })

  it('is the top of a night of Sleep, and where the list was on the way back', () => {
    expect(landingOf('PUSH', at('/sleep', '?month=2026-11'), at('/sleep', '?night=2026-11-04'), undefined)).toEqual({ at: 0 })
    expect(landingOf('POP', at('/sleep', '?night=2026-11-04'), at('/sleep', '?month=2026-11'), 1200)).toEqual({ at: 1200 })
    expect(landingOf('PUSH', at('/sleep'), at('/sleep', '?range=year'), undefined)).toBeNull()
  })

  it('is nowhere else for a choice on the same page', () => {
    expect(landingOf('PUSH', at('/fitness'), at('/fitness', '?range=year'), undefined)).toBeNull()
    expect(landingOf('REPLACE', at('/settings', '?withings=late'), at('/settings'), 300)).toBeNull()
    expect(landingOf('POP', null, at('/'), undefined)).toBeNull()
  })
})

describe('the title of the browser\'s tab', () => {
  it('says which page it is', () => {
    expect(['/calendar', '/records', '/', '/workouts/7'].map(titleOf))
      .toEqual(['Calendar - Trailden', 'Records - Trailden', 'Trailden', 'Trailden'])
  })
})
