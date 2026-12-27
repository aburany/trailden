// The one way a page (or a part of one) is loaded from a chunk of its own: React's `lazy` around a loader that
// knows about the reload guard. After an update, a chunk the old page asks for is gone; Vite then fires
// `vite:preloadError`, and when the guard reloads the page (api/client.ts) it cancels Vite's error, so the
// import resolves to nothing. `lazy` would throw on that and the error screen would flash while the page
// reloads: here the load just waits for the reload instead. (A test holds every `lazy(` in src/ to this file.)
//
// **A page whose file couldn't be had** (review report B, B2) fails with `PageFileError`, so the error screen
// (pages/RouteError.tsx) can tell it from a page that threw. Only a page load asks for the file again: the browser
// remembers a module that failed, and so does `lazy`.
//
// **The other pages load quietly** once the first one is done (`loadQuietly`, App.tsx), so they open at once, also
// offline. Nobody waits for such a file: when it fails, nothing is reloaded or shown for it.
import { createElement, lazy, type ComponentProps, type ComponentType, type FunctionComponent } from 'react'
import { isReloading, pageFiles } from './api/client'

type Module<T> = { default: T }

/** The loader `lazy` gets: the chunk's module; while the page reloads, a wait that never ends; a chunk that
 * loaded nothing otherwise is an error (the route's error screen). */
export function pageLoader<T>(load: () => Promise<Module<T> | undefined>): () => Promise<Module<T>> {
  return async () => {
    pageFiles.awaited += 1
    try {
      const module = await load()
      if (module !== undefined) return module
    } finally {
      pageFiles.awaited -= 1
    }
    if (isReloading()) return new Promise<Module<T>>(() => undefined)
    throw new Error('a page file loaded nothing')
  }
}

/** A page's file (or a chart's, or a map's) couldn't be loaded. */
export class PageFileError extends Error {}

// `ComponentType<any>`: React's own bound for what `lazy` takes.
export type LazyPage<T extends ComponentType<any>> = FunctionComponent<ComponentProps<T>> & { load: () => Promise<unknown> }

export function lazyPage<T extends ComponentType<any>>(load: () => Promise<Module<T>>): LazyPage<T> {
  const loader = pageLoader<T>(load)
  const Loaded = lazy<ComponentType<any>>(() => loader().catch((error: unknown) => {
    throw new PageFileError(error instanceof Error ? error.message : 'a page file is gone', { cause: error })
  }))
  const Page = (props: ComponentProps<T>) => createElement(Loaded, props)
  return Object.assign(Page, { load })
}

type Connection = { saveData?: boolean; effectiveType?: string }

/** Whether files nobody asked for may be loaded: not offline, not on a phone that saves data, not on a slow line. */
export function mayLoadQuietly(): boolean {
  const { onLine, connection } = navigator as Navigator & { connection?: Connection }
  return onLine !== false && connection?.saveData !== true && !/2g$/.test(connection?.effectiveType ?? '')
}

/** Loads these pages' files, one after the other. Stops at the first that fails: nobody waits for it. */
export async function loadQuietly(pages: { load: () => Promise<unknown> }[]): Promise<void> {
  for (const page of pages) {
    if (!mayLoadQuietly()) return
    pageFiles.quiet += 1
    try {
      if (await page.load() === undefined) return // Vite's error, taken by the client's guard
    } catch {
      return
    } finally {
      pageFiles.quiet -= 1
    }
  }
}
