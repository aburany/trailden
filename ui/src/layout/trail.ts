// Where he came from, and where he was on the page (review report B, B6). The browser's history is the truth; this
// adds two things to it.
//
// - **The page before.** Each entry of the history keeps the address of the one it was opened from (`from`, beside
//   React Router's own keys in `history.state`), so it lasts over a reload. A page opened directly (a new tab, a
//   bookmark) has none. `backTo` says where a page's back link leads.
// - **The scroll.** Each entry's position is kept while the app is open. Back (or forward) puts the page where it was, as
//   soon as it is tall enough again: its numbers may come a moment later. Another page starts at its top, and so does
//   another page of the list or another night of Sleep; a choice on the same page (a year, a sport, a range) moves nothing.
//
// `follow` is called by the router for every step, before the page is drawn (App.tsx); the frame calls `land` once it is.
import { PAGES } from './nav'

export type Step = 'PUSH' | 'REPLACE' | 'POP'
export type Place = { key: string; pathname: string; search: string; hash: string }

/** Where a step leaves the page: at its top, at a part of it, where it was then, or as it is. */
export type Landing = { at: number } | { part: string } | null

const LIST = '/workouts'
const NIGHT = 'night' // a night of Sleep has the page's address, with this in it: a page of its own to him
const HIS = ['wheel', 'touchstart', 'keydown', 'pointerdown'] // he moves the page himself: no more waiting
const WAIT_MS = 5_000 // a page that isn't tall enough by then stays where it got to

let last: Place | null = null
let from: string | null = null
let landing: Landing = null // of the last step, until the frame has taken it
const positions = new Map<string, number>()

export const addressOf = ({ pathname, search }: Pick<Place, 'pathname' | 'search'>): string => `${pathname}${search}`

export function landingOf(step: Step, before: Place | null, now: Place, kept: number | undefined): Landing {
  if (before === null || step === 'REPLACE') return null
  if (step === 'POP') return { at: kept ?? 0 }
  if (now.hash !== '') return { part: now.hash.slice(1) }
  const night = ({ search }: Place) => new URLSearchParams(search).get(NIGHT)
  return now.pathname !== before.pathname || now.pathname === LIST || night(now) !== night(before) ? { at: 0 } : null
}

/** The first place, as the app starts. */
export function start(place: Place): void {
  last = place
  from = (window.history.state as { from?: string } | null)?.from ?? null
  if (place.hash !== '') landing = { part: place.hash.slice(1) }
  window.history.scrollRestoration = 'manual'
  // Leaving (or reloading): the browser keeps the position itself.
  window.addEventListener('pagehide', () => {
    window.history.scrollRestoration = 'auto'
  })
  window.addEventListener('pageshow', () => {
    window.history.scrollRestoration = 'manual'
  })
}

/** One step of the router: called before the page is drawn. */
export function follow(place: Place, step: Step): void {
  const before = last
  if (before !== null) positions.set(before.key, window.scrollY)
  if (step === 'PUSH') from = before === null ? null : addressOf(before)
  if (step === 'POP') from = (window.history.state as { from?: string } | null)?.from ?? null
  else if (from !== null) window.history.replaceState({ ...window.history.state, from }, '')
  last = place
  landing = landingOf(step, before, place, positions.get(place.key))
}

/** The page of the last step is drawn: puts it where it lands, once it is tall enough. Returns how to stop waiting. */
export function land(): () => void {
  const to = landing
  landing = null
  if (to === null) return () => undefined
  const there = (): boolean => {
    if ('part' in to) {
      const part = document.getElementById(to.part)
      part?.scrollIntoView({ block: 'start' })
      return part !== null
    }
    window.scrollTo(0, to.at)
    return Math.abs(window.scrollY - to.at) <= 1
  }
  if (there()) return () => undefined
  const taller = new ResizeObserver(() => {
    if (there()) stop()
  })
  const stop = () => {
    taller.disconnect()
    window.clearTimeout(timer)
    for (const his of HIS) window.removeEventListener(his, stop)
  }
  const timer = window.setTimeout(stop, WAIT_MS)
  taller.observe(document.body)
  for (const his of HIS) window.addEventListener(his, stop, { passive: true })
  return stop
}

/** Where the back link of a page leads (its address, and the word on it): the page he came from, else `fallback`. */
export function backTo(came: string | null, fallback: string): { href: string; label: string; back: boolean } {
  const page = (address: string) => PAGES.find(({ path }) => path === address.split(/[?#]/)[0])
  if (came === null) return { href: fallback, label: page(fallback)?.label ?? 'Back', back: false }
  return { href: came, label: page(came)?.label ?? 'Back', back: true }
}

/** The address of the page this one was opened from; null: opened directly. */
export function cameFrom(): string | null {
  return from
}
