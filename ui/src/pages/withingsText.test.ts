// The words cover every code the server knows (read from its own files), and hold no value.
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import type { Withings } from '../api/withings'
import { ENDINGS, REFUSED, RESULTS, TOLD, UNCHANGED, countsText, endingOf, lastText, mustReconnect, nightsRefused, nightsText, resultText, unreadableText } from './withingsText'

const ROOT = fileURLToPath(new URL('../../../', import.meta.url))

async function words(path: string, name: string): Promise<string[]> {
  const text = await readFile(`${ROOT}${path}`, 'utf8')
  const body = new RegExp(`class ${name}\\(StrEnum\\):([\\s\\S]*?)\\n\\n\\n`).exec(text)?.[1] ?? ''
  return [...body.matchAll(/^ {4}[A-Z_]+ = "([a-z_]+)"/gm)].map((found) => found[1])
}

const STATE = 'web/src/trailden_web/training/withings_state.py'
const NONE = { new: 0, changed: 0, removed: 0, doubtful: 0, others: 0, odd: 0, not_believed: 0, nights_new: 0, nights_changed: 0, nights_removed: 0, nights_others: 0, nights_odd: 0,
  nights_not_believed: 0, withings_status: 0 }
const FOUND: Withings = {
  has_key: true, has_storage_key: true, connected: true, running: false, last_run_at: '2026-12-20T09:00:00+01:00', last_ok_at: '2026-12-20T09:00:00+01:00',
  hold_until: null, result: 'ok', counts: { ...NONE, new: 2 }, scale_weights: 2, unreadable: 0, nights: 0, unreadable_nights: 0, nights_result: '', sleep_refused: false,
}

describe('the words of the Withings part', () => {
  it('has one for every ending and every refusal of the server', async () => {
    const endings = await words(STATE, 'Ending')
    expect(endings.length).toBeGreaterThan(8)
    expect(Object.keys(ENDINGS)).toEqual(endings)
    expect(Object.keys(REFUSED).sort()).toEqual((await words(STATE, 'Refusal')).sort())
    expect([...Object.keys(TOLD), 'nothing']).toEqual(await words(STATE, 'Told'))
  })

  it('never says "not connected" next to a connection that works', () => {
    for (const ending of Object.keys(ENDINGS)) {
      if (ending === 'connected') expect(endingOf(ending, true)).toBe(ENDINGS.connected)
      else expect(endingOf(ending, true).text).toBe(UNCHANGED)
      expect(endingOf(ending, false)).toBe(ENDINGS[ending])
    }
  })

  it('has one for every result that a fetch can end with, and never shows a code it does not know', async () => {
    const codes = await words('connectors/src/trailden_connectors/errors.py', 'ErrorCode')
    // The client of Withings never gives these: they are about downloads and Garmin, or say "not understood".
    const others = codes.filter((code) => !(code in RESULTS))
    expect(others.filter((code) => !code.startsWith('download') && !['not_found', 'http_error', 'bad_token', 'bad_response', 'response_too_large'].includes(code))).toEqual([])
    for (const code of [...others, 'whatever']) expect(resultText(code)).toBe('Withings answered something the app does not understand.')
    for (const own of ['stopped', 'cut_off', 'list_not_believed', 'nights_not_believed', 'login_lost', 'login_not_saved', 'no_storage_key', 'internal_error']) expect(RESULTS).toHaveProperty(own)
    expect([resultText(''), resultText('ok')]).toEqual([null, null])
  })

  it('says what to do about weights that can’t be read', () => {
    expect([unreadableText(FOUND), mustReconnect(FOUND)]).toEqual([null, false])
    const one = { ...FOUND, unreadable: 1 }
    expect(unreadableText(one)).toContain('1 weight from Withings can’t be read any more')
    expect(unreadableText(one)).toContain('have changed. The next fetch puts that right. The weights')
    for (const not of [{ result: 'list_not_believed' }, { nights_result: 'nights_not_believed' }]) expect(unreadableText({ ...one, ...not })).toContain('have changed. The weights')
    expect(mustReconnect(one)).toBe(false)
    const all = { ...FOUND, unreadable: 2 }
    expect(unreadableText(all)).toMatch(/^Everything from Withings \(2 weights\) can’t .* Connect Withings again and they are fetched again\. The weights you typed in/)
    expect(mustReconnect(all)).toBe(true)
    // The nights count with the weights: some of all of it, or all of it.
    const nights = { ...all, nights: 30 }
    expect([unreadableText(nights), mustReconnect(nights)]).toEqual([expect.stringMatching(/^2 weights from Withings can’t .* The next fetch puts that right/), false])
    const none = { ...nights, unreadable_nights: 30 }
    expect([unreadableText(none), mustReconnect(none)]).toEqual([expect.stringContaining('(2 weights and 30 nights)'), true])
    expect(mustReconnect({ ...FOUND, scale_weights: 0, nights: 3, unreadable_nights: 3 })).toBe(true) // a mat and no scale
    expect(unreadableText({ ...FOUND, nights: 3, unreadable_nights: 1 })).toContain('1 night from Withings')
    expect(unreadableText({ ...one, connected: false })).toContain('Connect Withings again')
    // He has signed in again: the first fetch writes them.
    expect([unreadableText({ ...all, running: true }), mustReconnect({ ...all, running: true })]).toEqual([null, false])
    expect(mustReconnect({ ...FOUND, running: true, result: 'login_lost' })).toBe(true)
    // No key at all has words of its own.
    expect(unreadableText({ ...all, has_storage_key: false })).toBeNull()
  })

  it('says when only the nights didn’t come', () => {
    expect(nightsText('')).toBeNull()
    expect(nightsText('http_error')).toBe('Your weights came, your nights didn’t: Withings answered something the app does not understand. The app tries again.')
    expect(nightsText('service_unavailable')).toBe('Your weights came, your nights didn’t: Withings didn’t answer. The app tries again.')
    expect(nightsText('forbidden')).toContain('didn’t allow it. The app tries again. If it stays so, connect Withings again.')
    expect(nightsText('nights_not_believed')).toContain('so none was deleted here')
    expect([nightsRefused(FOUND), nightsRefused({ ...FOUND, nights_result: 'token_rejected' }), nightsRefused({ ...FOUND, nights_result: 'http_error' })]).toEqual([false, true, false])
  })

  it('says what a fetch did', () => {
    expect(countsText(NONE)).toBe('Nothing new.')
    expect(countsText({ ...NONE, new: 3, changed: 1, removed: 2 })).toBe('Weights: 3 new, 1 corrected, 2 removed.')
    expect(countsText({ ...NONE, new: 1, nights_new: 2, nights_changed: 1 })).toBe('Weights: 1 new. Nights: 2 new, 1 corrected.')
    expect(countsText({ ...NONE, nights_removed: 1, nights_others: 2, nights_odd: 1 })).toBe('Nights: 1 removed. 3 times in bed were left out: not from a sleep mat.')
    expect(countsText({ ...NONE, nights_odd: 1 })).toBe('Nothing new. 1 time in bed was left out: nothing the app can read.')
    expect(countsText({ ...NONE, nights_not_believed: 21 })).toContain('21 nights are missing from Withings\' list')
    expect(countsText({ ...NONE, doubtful: 1 })).toBe('Nothing new. 1 measurement was left out: not surely yours.')
    expect(countsText({ ...NONE, odd: 2 })).toBe('Nothing new. 2 measurements were left out: no weight the app can read.')
    expect(countsText({ ...NONE, not_believed: 40 })).toContain('40 weights are missing from Withings\' list')
  })

  it('says when, on the clock of the server\'s answer', () => {
    expect(lastText(FOUND, Date.parse('2026-12-20T12:00:00+01:00'))).toBe('Last fetched Sun 20 Dec 2026, 09:00. Weights: 2 new.')
    // A try that failed is not a fetch.
    const failed = { ...FOUND, result: 'network_error', last_ok_at: '2026-12-13T06:00:00+01:00' }
    expect(lastText(failed)).toBe('Last fetched Sun 13 Dec 2026, 06:00. Last tried Sun 20 Dec 2026, 09:00.')
    expect(lastText({ ...failed, last_ok_at: null })).toBe('Last tried Sun 20 Dec 2026, 09:00.')
    expect(lastText({ ...FOUND, running: true })).toBe('Fetching…')
    expect(lastText({ ...FOUND, last_run_at: null })).toBe('Not fetched yet.')
    // It fetches twice a day: "ok" and nothing for more than a day and a half is what Home calls "doesn't work".
    const at = Date.parse(FOUND.last_run_at ?? '')
    expect(lastText(FOUND, at + 36 * 3_600_000)).not.toContain('should have')
    expect(lastText(FOUND, at + 37 * 3_600_000)).toBe('Last fetched Sun 20 Dec 2026, 09:00. Weights: 2 new. It should have fetched again since then: the page Status says whether the worker runs.')
  })
})
