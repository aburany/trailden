// The error screen of the whole app (the root route's errorElement, review of 7.0, S3): a page that threw while
// it rendered, or a page file that couldn't be loaded. Our own words instead of React Router's screen, and two
// plain links that work whatever the app's state: the same page loaded afresh, and the status page (a server
// page with no script, which works even when the pages don't). While the page is already reloading (a page
// file an update removed), nothing to explain: it says so.
import { useRouteError } from 'react-router'
import { isReloading } from '../api/client'
import { Heading } from '../catalyst/heading'
import { Text } from '../catalyst/text'
import { Problem } from './Problem'

const LINK = 'text-zinc-950 underline decoration-zinc-950/50 hover:decoration-zinc-950 dark:text-white dark:decoration-white/50 dark:hover:decoration-white'

export function RouteError() {
  const error = useRouteError()
  if (isReloading()) {
    return (
      <main className="p-6 lg:p-10" data-route-error="reloading">
        <Text>Reloading the page…</Text>
      </main>
    )
  }
  // A plain link to this page (not the router's): the browser loads it afresh, with the current build.
  const here = `${window.location.pathname}${window.location.search}`
  return (
    <main className="p-6 lg:p-10" data-route-error="shown">
      <Heading>Trailden</Heading>
      <div className="mt-4 max-w-xl">
        <Problem error={error} />
      </div>
      <Text className="mt-6">
        <a href={here} className={LINK} data-reload-link>
          Reload the page
        </a>
        {' · '}
        <a href="/status" className={LINK}>
          Status
        </a>
      </Text>
    </main>
  )
}
