// A small notice at the top of every page while something waits for the worker (GET freshness, design review
// S3): "updating" while it works, "stuck" when nothing works on it (no job of this athlete waits or runs, or the
// worker is silent), with the plain link to the status page (a server page: it works without the app). Nothing
// when all is up to date, or when the answer can't be had (the page's own call shows that problem).
import { ArrowPathIcon, ExclamationTriangleIcon } from '@heroicons/react/20/solid'
import { useFreshness, type Freshness } from '../api/freshness'
import { TextLink } from '../catalyst/text'

const WHY: Record<Freshness['why'][number], string> = {
  worker_silent: 'the worker hasn\'t been seen for over five minutes',
  no_job: 'no job is waiting for it',
  job_failed: 'a job failed',
}

export function FreshnessNotice() {
  const { data } = useFreshness()
  if (data === undefined || !data.pending) return null
  if (data.stalled) {
    return (
      <div role="status" data-freshness="stalled" className="mb-6 flex gap-x-3 rounded-lg bg-amber-50 px-4 py-3 text-sm/6 text-amber-900 ring-1 ring-amber-600/20 dark:bg-amber-400/10 dark:text-amber-200 dark:ring-amber-400/20">
        <ExclamationTriangleIcon aria-hidden="true" className="mt-0.5 size-5 flex-none text-amber-500" />
        <p>
          Stuck: new numbers wait for the worker, but {data.why.map((code) => WHY[code]).join(', and ')}. The
          pages show what was worked out before. See the{' '}
          <TextLink href="/status" className="text-amber-950 dark:text-amber-100">status page</TextLink>.
        </p>
      </div>
    )
  }
  return (
    <div role="status" data-freshness="pending" className="mb-6 flex gap-x-3 rounded-lg bg-zinc-50 px-4 py-3 text-sm/6 text-zinc-700 ring-1 ring-zinc-950/5 dark:bg-white/5 dark:text-zinc-300 dark:ring-white/10">
      <ArrowPathIcon aria-hidden="true" className="mt-0.5 size-5 flex-none text-zinc-400" />
      <p>Updating: the worker is working out new numbers. This page refreshes by itself when it is done.</p>
    </div>
  )
}
