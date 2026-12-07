// A page file that loads nothing (Vite, when the reload guard took its error) waits for the reload; outside a
// reload it is an error for the route's error screen (review of 7.0, S3).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

let reloads: number

beforeEach(() => {
  reloads = 0
  vi.stubGlobal('window', {
    location: { href: 'https://trailden.example.invalid/workouts/42', reload: () => { reloads += 1 }, replace: () => undefined },
    sessionStorage: { getItem: () => null, setItem: () => undefined },
    addEventListener: () => undefined,
  })
  vi.stubGlobal('navigator', { onLine: true })
  vi.spyOn(console, 'warn').mockImplementation(() => undefined)
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

async function fresh() {
  vi.resetModules() // the reload flag lives in client.ts: a fresh one per test
  return { ...(await import('./lazyPage')), ...(await import('./api/client')) }
}

const STILL_WAITING = Symbol('still waiting')

async function settled<T>(promise: Promise<T>): Promise<T | typeof STILL_WAITING> {
  return Promise.race([promise, new Promise<typeof STILL_WAITING>((resolve) => setTimeout(() => resolve(STILL_WAITING), 50))])
}

describe('a page file', () => {
  it('that loads is the page', async () => {
    const { pageLoader } = await fresh()
    const page = { default: () => null }
    expect(await pageLoader(async () => page)()).toBe(page)
  })

  it('that loads nothing while the page reloads waits for the reload (no error screen flashes)', async () => {
    const { pageLoader, reloadOnce } = await fresh()
    expect(reloadOnce('a page file is gone')).toBe(true)
    expect(await settled(pageLoader(async () => undefined)())).toBe(STILL_WAITING)
    expect(reloads).toBe(1)
  })

  it('that loads nothing otherwise is an error for the error screen', async () => {
    const { pageLoader } = await fresh()
    await expect(pageLoader(async () => undefined)()).rejects.toThrow('a page file loaded nothing')
  })

  it('that fails to load fails (the error screen)', async () => {
    const { pageLoader } = await fresh()
    await expect(pageLoader(() => Promise.reject(new TypeError('Failed to fetch dynamically imported module')))())
      .rejects.toThrow('dynamically imported')
  })
})
