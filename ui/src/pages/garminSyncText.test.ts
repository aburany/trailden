// The Garmin sync's words: every code has some, what to do is said, and no sentence breaks on a count of one.
import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import type { GarminSync, GarminSyncResult } from '../api/garminSync'
import { OUTCOMES, REASONS, REFUSALS, cameText, missingTexts, momentText, outcomeOf, reasonText, stateText, whyNotNow } from './garminSyncText'

const NONE = { listed: 0, came: 0, had: 0, unread: 0, simple: 0, failed: 0, outside: 0 }

function sync(changes: Partial<GarminSync> = {}): GarminSync {
  return {
    enabled: true, running: false, asked: false, result: 'ok', last_run: '2026-12-20T14:05:00+01:00', last_ok: null,
    failing_since: null, next_run: '2026-12-20T15:05:00+01:00', hold_until: null, counts: NONE, came_total: 0,
    retrying: 0, given_up: 0, no_file: 0, missed: [], ...changes,
  }
}

function codes(name: string): string[] {
  const contract = JSON.parse(readFileSync(new URL('../../../web/openapi.json', import.meta.url), 'utf8'))
  return contract.components.schemas[name].enum
}

describe('the words', () => {
  it('cover every code of the API', () => {
    expect(Object.keys(OUTCOMES).sort()).toEqual(codes('GarminSyncResult').sort())
    expect(Object.keys(REASONS).sort()).toEqual(codes('GarminSyncReason').sort())
    expect(outcomeOf(null).good).toBe(false)
    expect(reasonText(null)).toContain('doesn\'t know')
  })

  it.each<GarminSyncResult>(['no_key', 'key_rejected', 'forbidden'])('%s: says how to put in a new key', (result) => {
    expect(OUTCOMES[result].todo).toContain('ops/set-secret.sh garmin')
  })

  it('say what to do for every failure', () => {
    for (const outcome of Object.values(OUTCOMES)) expect(outcome.todo === null).toBe(outcome.good)
  })

  it('cover every refusal', () => {
    const page = readFileSync(new URL('../../../web/src/trailden_web/training/garmin_sync_state.py', import.meta.url), 'utf8')
    expect(Object.keys(REFUSALS).sort()).toEqual([...page.matchAll(/^ {4}[A-Z_]+ = "(sync_\w+)"/gm)].map((found) => found[1]).sort())
  })
})

describe('a run', () => {
  it('says what came', () => {
    expect(cameText({ counts: NONE })).toBe('Nothing new.')
    expect(cameText({ counts: { ...NONE, came: 1 } })).toBe('1 new workout.')
    expect(cameText({ counts: { ...NONE, came: 2, simple: 1, had: 1, unread: 2, failed: 1 } }))
      .toBe('3 new workouts, 1 file was here already, 2 files came but can\'t be read, 1 workout didn\'t come.')
  })

  it('has its moment on the home zone\'s clock, as sent', () => {
    expect(momentText('2026-12-20T23:59:07.123456+01:00')).toBe('Sun 20 Dec 2026, 23:59')
  })
})

describe('the line under the switch', () => {
  it.each<[Partial<GarminSync>, string]>([
    [{ enabled: false, last_run: null }, 'Off.'],
    [{ enabled: false }, 'Off. The workouts that came stay.'],
    [{ running: true }, 'Syncing now.'],
    [{ asked: true }, 'Asked for. It starts in a moment.'],
    [{ last_run: null, next_run: null }, 'On. The first sync starts in a moment.'],
    [{}, 'On. The next sync is after Sun 20 Dec 2026, 15:05.'],
    [{ hold_until: '2026-12-20T15:05:00+01:00' }, 'On. It asks Garmin again after Sun 20 Dec 2026, 15:05.'],
    [{ next_run: '2026-12-20T14:30:00+01:00' }, 'On. The next sync starts within five minutes.'],
    [{ next_run: '2026-12-20T14:05:00+01:00' }, 'On. The next sync should have begun after Sun 20 Dec 2026, 14:05. The page Status says whether the worker runs.'],
    [{ next_run: null }, 'On. The next sync starts within five minutes.'],
    [{ next_run: null, result: 'no_key' }, 'On.'],
  ])('%j', (changes, text) => {
    expect(stateText(sync(changes), Date.parse('2026-12-20T14:40:00+01:00'))).toBe(text)
  })

  it('says why "Sync now" waits, only then', () => {
    expect(whyNotNow(sync())).toBeNull()
    expect(whyNotNow(sync({ enabled: false, hold_until: '2026-12-20T15:05:00+01:00' }))).toBeNull()
    expect(whyNotNow(sync({ hold_until: '2026-12-20T15:05:00+01:00' }))).toContain('after Sun 20 Dec 2026, 15:05')
  })
})

it('counts what is missing', () => {
  expect(missingTexts(sync())).toEqual([])
  const [retry, simple] = missingTexts(sync({ retrying: 1, no_file: 1 }))
  expect(retry).toContain('1 workout didn\'t come yet')
  expect(simple).toContain('1 workout has no recording')
  expect(missingTexts(sync({ no_file: 3 }))[0]).toContain('They are left out')
})
