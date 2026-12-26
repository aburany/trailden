// What a page shows when a call failed: the API's code, never an empty page that looks like "no data". When the
// server couldn't be reached (offline, or the reload guard held back a second reload), a "Try again" asks
// again, if the page gave one (`retry`): an answer of the API (ApiError) is the answer, asking again changes
// nothing, so it gets no button.
//
// The text is a plain <p>, not Catalyst's Text: Text sets its own grey, and between two colour classes the
// stylesheet's order decides, not the order in the attribute (it showed grey, 7.0 fix round). A page that knows
// what an API's code means gives the words (`what`); the code follows them.
import { Button } from '../catalyst/button'
import { ApiError, ServerUnreachable } from '../api/client'

const RED = 'text-base/6 text-red-700 sm:text-sm/6 dark:text-red-400'

export function Problem({ error, retry, what: words = null }: { error: unknown; retry?: () => void; what?: string | null }) {
  let what = 'Something went wrong.'
  if (error instanceof ServerUnreachable && error.offline) {
    what = 'This device is offline, so the server can\'t be reached. Try again once it is back online.'
  } else if (error instanceof ServerUnreachable) {
    what = `The server can't be reached right now (${error.reason}). Try again, or reload the page, in a moment.`
  } else if (error instanceof ApiError) {
    what = words === null ? `The server said no (${error.code}).` : `${words} (${error.code})`
  }
  return (
    <div role="alert" data-problem={error instanceof ServerUnreachable && error.offline ? 'offline' : 'error'}
      data-problem-code={error instanceof ApiError ? error.code : undefined}>
      <p data-slot="text" className={RED}>{what}</p>
      {retry && error instanceof ServerUnreachable && (
        <Button outline className="mt-3" onClick={retry}>
          Try again
        </Button>
      )}
    </div>
  )
}

/** What a form (or a button) shows when its save didn't go through. A server that can't be reached never reloads the
 * page (client.ts), and what was typed is still in the form. Only an expired login is surely "not saved": the request
 * never reached the app. Without an answer the save may be stored all the same (the answer got lost on its way), so
 * the words say "may not". The login is renewed in another tab (Cloudflare's login page needs a page of its own; the
 * cookie it sets is this tab's too). An answer of the API is the page's `Problem`, in the page's words.
 *
 * - A form: pressing Save again is the way on, and does no harm: it stores the same values once more.
 * - A button on a list (`shows`): not to be pressed blindly, since the list may have moved on. `shows` names what
 *   says how things stand, with its verb: "the list shows". */
export function SaveProblem({ error, what = null, shows = null }: { error: unknown; what?: string | null; shows?: string | null }) {
  if (!(error instanceof ServerUnreachable)) return <Problem error={error} what={what} />
  const why = error.offline ? 'This device is offline' : `The server can't be reached right now (${error.reason})`
  return (
    <div role="alert" data-save-failed={error.offline ? 'offline' : error.login ? 'login' : 'unreachable'}>
      {error.login ? (
        <p className={RED}>
          Not saved: your login ran out.{shows === null && ' What you typed is still here.'}{' '}
          <a href="/" target="_blank" rel="noopener" className="font-medium underline">Log in again in a new tab</a>,
          then come back{shows === null ? ' and press Save again' : ' and try again'}.
        </p>
      ) : shows === null ? (
        <p className={RED}>
          {why}, so this may not be saved. What you typed is still here. Press Save again
          {error.offline ? ' once it is back online' : ' in a moment'}: saving twice does no harm.
        </p>
      ) : (
        <p className={RED}>{why}, so this may or may not be done. Once this page can refresh, {shows} what is stored: look there first.</p>
      )}
    </div>
  )
}

/** Above a page that shows an answer whose refresh failed (page fixes, C4): the page stays as it is, and says so.
 * Nothing when the refresh went well, or when there is no answer at all (the page then shows its `Problem`). */
export function RefreshProblem({ query }: { query: { isError: boolean; data: unknown; error: unknown; refetch: () => unknown } }) {
  if (!query.isError || query.data === undefined) return null
  const { error } = query
  const why = error instanceof ApiError ? `the server said no (${error.code})`
    : error instanceof ServerUnreachable && error.offline ? 'this device is offline'
      : error instanceof ServerUnreachable ? `the server can't be reached (${error.reason})` : 'something went wrong'
  return (
    <div role="status" data-refresh-failed="" className="mb-6 flex flex-wrap items-center justify-between gap-x-6 gap-y-2 rounded-lg bg-amber-50 px-4 py-3 text-sm/6 text-amber-900 ring-1 ring-amber-600/20 dark:bg-amber-400/10 dark:text-amber-200 dark:ring-amber-400/20">
      <p>This page couldn&apos;t refresh: {why}. It shows what it had before.</p>
      <Button outline onClick={() => void query.refetch()}>Try again</Button>
    </div>
  )
}
