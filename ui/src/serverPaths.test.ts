// The client's list of server paths is the server's own (web/src/trailden_web/views.py, RESERVED).
import { readFile } from 'node:fs/promises'
import { describe, expect, it } from 'vitest'
import { SERVER_PREFIXES, isServerPath } from './serverPaths'

describe('server paths', () => {
  it('are the ones the server reserves', async () => {
    const views = await readFile(new URL('../../web/src/trailden_web/views.py', import.meta.url), 'utf8')
    const found = /^RESERVED = \(([^)]*)\)/m.exec(views)
    expect(found).not.toBeNull()
    const reserved = [...found![1].matchAll(/"([^"]+)"/g)].map((match) => match[1])
    expect([...SERVER_PREFIXES]).toEqual(reserved)
  })
  it('are never client routes', () => {
    expect(isServerPath('/status')).toBe(true)
    expect(isServerPath('/status?requested=check')).toBe(true)
    expect(isServerPath('/api/v1/me')).toBe(true)
    expect(isServerPath('https://example.invalid/')).toBe(true)
    expect(isServerPath('//example.invalid/')).toBe(true)
    expect(isServerPath('/')).toBe(false)
    expect(isServerPath('/settings')).toBe(false)
    expect(isServerPath('/statusx')).toBe(false)
  })
})
