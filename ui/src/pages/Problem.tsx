// What a page shows when a call failed: the API's code, never an empty page that looks like "no data".
import { Text } from '../catalyst/text'
import { ApiError, ServerUnreachable } from '../api/client'

export function Problem({ error }: { error: unknown }) {
  let what = 'Something went wrong.'
  if (error instanceof ServerUnreachable) {
    what = `The server can't be reached right now (${error.reason}). Reload the page in a moment.`
  } else if (error instanceof ApiError) {
    what = `The server said no (${error.code}).`
  }
  return (
    <Text role="alert" className="text-red-700 dark:text-red-400">
      {what}
    </Text>
  )
}
