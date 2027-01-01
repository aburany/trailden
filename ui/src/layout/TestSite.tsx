// On a test site (made-up data, next to the real copy) every page says so. The server marks the shell there
// (trailden_web/testsite.py); the real copy's shell never has the mark.
import { BeakerIcon } from '@heroicons/react/20/solid'

export const TEST_SITE = document.querySelector('meta[name="trailden-test-site"]') !== null

export function TestSiteNotice() {
  if (!TEST_SITE) return null
  return (
    <div role="note" data-test-site className="mb-6 flex gap-x-3 rounded-lg bg-amber-50 px-4 py-3 text-sm/6 text-amber-900 ring-1 ring-amber-600/20 dark:bg-amber-400/10 dark:text-amber-200 dark:ring-amber-400/20">
      <BeakerIcon aria-hidden="true" className="mt-0.5 size-5 flex-none text-amber-500" />
      <p><strong className="font-semibold">Test site.</strong> Everything here is made up.</p>
    </div>
  )
}
