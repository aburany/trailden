// The one way a page (or a part of one) is loaded from a chunk of its own: React's `lazy` around a loader that
// knows about the reload guard. After an update, a chunk the old page asks for is gone; Vite then fires
// `vite:preloadError`, and when the guard reloads the page (api/client.ts) it cancels Vite's error, so the
// import resolves to nothing. `lazy` would throw on that and the error screen would flash while the page
// reloads: here the load just waits for the reload instead. (A test holds every `lazy(` in src/ to this file.)
import { lazy, type ComponentType } from 'react'
import { isReloading } from './api/client'

type Module<T> = { default: T }

/** The loader `lazy` gets: the chunk's module; while the page reloads, a wait that never ends; a chunk that
 * loaded nothing otherwise is an error (the route's error screen). */
export function pageLoader<T>(load: () => Promise<Module<T> | undefined>): () => Promise<Module<T>> {
  return async () => {
    const module = await load()
    if (module !== undefined) return module
    if (isReloading()) return new Promise<Module<T>>(() => undefined)
    throw new Error('a page file loaded nothing')
  }
}

// `ComponentType<any>`: React's own bound for what `lazy` takes.
export function lazyPage<T extends ComponentType<any>>(load: () => Promise<Module<T>>) {
  return lazy(pageLoader<T>(load))
}
