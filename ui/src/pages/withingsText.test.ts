// The words cover every code the server knows (read from its own files), and hold no value.
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import type { Withings } from '../api/withings'
import { ENDINGS, REFUSED, RESULTS, TOLD, UNCHANGED, countsText, endingOf, lastText, resultText } from './withingsText'

const ROOT = fileURLToPath(new URL('../../../', import.meta.url))

async function words(path: string, name: string): Promise<string[]> {
  const text = await readFile(`${ROOT}${path}`, 'utf8')
  const body = new RegExp(`class ${name}\\(StrEnum\\):([\\s\\S]*?)\\n\\n\\n`).exec(text)?.[1] ?? ''
  return [...body.matchAll(/^ {4}[A-Z_]+ = "([a-z_]+)"/gm)].map((found) => found[1])
}

const STATE = 'web/src/trailden_web/training/withings_state.py'
const NONE = { new: 0, changed: 0, removed: 0, doubtful: 0, others: 0, odd: 0, not_believed: 0, withings_status: 0 }
const FOUND: Withings = {
  has_key: true, connected: true, running: false, last_run_at: '2026-12-20T09:00:00+01:00', last_ok_at: '2026-12-20T09:00:00+01:00',
  hold_until: null, result: 'ok', counts: { ...NONE, new: 2 }, scale_weights: 2,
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
    for (const own of ['stopped', 'cut_off', 'list_not_believed', 'login_lost', 'login_not_saved', 'internal_error']) expect(RESULTS).toHaveProperty(own)
    expect([resultText(''), resultText('ok')]).toEqual([null, null])
  })

  it('says what a fetch did', () => {
    expect(countsText(NONE)).toBe('Nothing new.')
    expect(countsText({ ...NONE, new: 3, changed: 1, removed: 2 })).toBe('3 new, 1 corrected, 2 removed.')
    expect(countsText({ ...NONE, doubtful: 1 })).toBe('Nothing new. 1 measurement was left out: not surely yours.')
    expect(countsText({ ...NONE, odd: 2 })).toBe('Nothing new. 2 measurements were left out: no weight the app can read.')
    expect(countsText({ ...NONE, not_believed: 40 })).toContain('40 weights are missing from Withings\' list')
  })

  it('says when, on the clock of the server\'s answer', () => {
    expect(lastText(FOUND, Date.parse('2026-12-20T12:00:00+01:00'))).toBe('Last fetched Sun 20 Dec 2026, 09:00. 2 new.')
    // A try that failed is not a fetch.
    const failed = { ...FOUND, result: 'network_error', last_ok_at: '2026-12-13T06:00:00+01:00' }
    expect(lastText(failed)).toBe('Last fetched Sun 13 Dec 2026, 06:00. Last tried Sun 20 Dec 2026, 09:00.')
    expect(lastText({ ...failed, last_ok_at: null })).toBe('Last tried Sun 20 Dec 2026, 09:00.')
    expect(lastText({ ...FOUND, running: true })).toBe('Fetching…')
    expect(lastText({ ...FOUND, last_run_at: null })).toBe('Not fetched yet.')
    // It fetches every six hours: "ok" and nothing for more than a day and six hours is what Home calls "doesn't work".
    const at = Date.parse(FOUND.last_run_at ?? '')
    expect(lastText(FOUND, at + 30 * 3_600_000)).not.toContain('should have')
    expect(lastText(FOUND, at + 31 * 3_600_000)).toBe('Last fetched Sun 20 Dec 2026, 09:00. 2 new. It should have fetched again since then: the page Status says whether the worker runs.')
  })
})
