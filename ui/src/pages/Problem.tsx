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
      <p data-slot="text" className="text-base/6 text-red-700 sm:text-sm/6 dark:text-red-400">{what}</p>
      {retry && error instanceof ServerUnreachable && (
        <Button outline className="mt-3" onClick={retry}>
          Try again
        </Button>
      )}
    </div>
  )
}
