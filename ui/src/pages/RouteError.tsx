// What stands in a page's place when it threw while it rendered, or when its file couldn't be loaded (review of 7.0,
// S3; report B, B2): our own words instead of React Router's screen. Inside the app's frame, so the menu stays
// (App.tsx); once more around the frame itself, for an error of the frame.
//
// A page whose file couldn't be loaded comes by itself: as soon as the browser says it is online and the server
// answers, the page is loaded afresh (a browser never asks again for a module that failed, so nothing less helps). By the
// reload guard, so a file that is gone for good can't make it go round and round: then the link is left.
//
// Two plain links that work whatever the app's state: the same page loaded afresh, and the status page (a server
// page with no script, which works even when the pages don't). While the page is already reloading (a page
// file an update removed), nothing to explain: it says so.
import { useEffect, useSyncExternalStore } from 'react'
import { useLocation, useRouteError } from 'react-router'
import { isReloading, reloadOnce } from '../api/client'
import { fetchFreshness } from '../api/freshness'
import { Heading } from '../catalyst/heading'
import { Text } from '../catalyst/text'
import { PageFileError } from '../lazyPage'
import { Problem } from './Problem'

const LINK = 'text-zinc-950 underline decoration-zinc-950/50 hover:decoration-zinc-950 dark:text-white dark:decoration-white/50 dark:hover:decoration-white'
const PROBE_MS = 5_000 // online, but the server doesn't answer yet: asked again after this

function onlineChanges(changed: () => void): () => void {
  window.addEventListener('online', changed)
  window.addEventListener('offline', changed)
  return () => {
    window.removeEventListener('online', changed)
    window.removeEventListener('offline', changed)
  }
}

export function RouteError() {
  const error = useRouteError()
  const online = useSyncExternalStore(onlineChanges, () => navigator.onLine !== false)
  const location = useLocation()
  const missing = error instanceof PageFileError
  useEffect(() => {
    if (!missing || !online || isReloading()) return
    let timer: number | undefined
    let gone = false
    const probe = () => {
      fetchFreshness({ background: true }).then(
        () => {
          if (!gone) reloadOnce('the server is back')
        },
        () => {
          if (!gone) timer = window.setTimeout(probe, PROBE_MS)
        })
    }
    probe()
    return () => {
      gone = true
      window.clearTimeout(timer)
    }
  }, [missing, online])
  if (isReloading()) {
    return (
      <div data-route-error="reloading">
        <Text>Reloading the page…</Text>
      </div>
    )
  }
  return (
    <div data-route-error={missing ? online ? 'missing' : 'offline' : 'shown'}>
      <Heading>{!missing ? 'This page doesn\u2019t work' : online ? 'This page couldn\u2019t be loaded' : 'You are offline'}</Heading>
      <div className="mt-4 max-w-xl">
        {!missing ? <Problem error={error} />
          : online ? <Text role="status">The server didn&apos;t send this page. Reload it in a moment.</Text>
            : <Text role="status">This page isn&apos;t on this device yet. It opens by itself once you are back online.</Text>}
      </div>
      <Text className="mt-6">
        {/* A plain link to this page (not the router's): the browser loads it afresh, with the current build. */}
        <a href={`${location.pathname}${location.search}`} className={LINK} data-reload-link>
          Reload the page
        </a>
        {' · '}
        <a href="/status" className={LINK}>
          Status
        </a>
      </Text>
    </div>
  )
}

/** The same around the frame: no menu to stand in, so a margin of its own. */
export function AppError() {
  return <main className="p-6 lg:p-10"><RouteError /></main>
}
