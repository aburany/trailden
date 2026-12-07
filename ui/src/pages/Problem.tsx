// What a page shows when a call failed: the API's code, never an empty page that looks like "no data". When the
// server couldn't be reached (offline, or the reload guard held back a second reload), a "Try again" asks
// again, if the page gave one (`retry`): an answer of the API (ApiError) is the answer, asking again changes
// nothing, so it gets no button.
import { Button } from '../catalyst/button'
import { Text } from '../catalyst/text'
import { ApiError, ServerUnreachable } from '../api/client'

export function Problem({ error, retry }: { error: unknown; retry?: () => void }) {
  let what = 'Something went wrong.'
  if (error instanceof ServerUnreachable && error.offline) {
    what = 'This device is offline, so the server can\'t be reached. Try again once it is back online.'
  } else if (error instanceof ServerUnreachable) {
    what = `The server can't be reached right now (${error.reason}). Try again, or reload the page, in a moment.`
  } else if (error instanceof ApiError) {
    what = `The server said no (${error.code}).`
  }
  return (
    <div role="alert" data-problem={error instanceof ServerUnreachable && error.offline ? 'offline' : 'error'}>
      <Text className="text-red-700 dark:text-red-400">{what}</Text>
      {retry && error instanceof ServerUnreachable && (
        <Button outline className="mt-3" onClick={retry}>
          Try again
        </Button>
      )}
    </div>
  )
}
