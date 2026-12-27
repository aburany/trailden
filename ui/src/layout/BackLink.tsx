// The link back at the top of a page that is reached from others (a workout's): to the page he came from, as he left it
// (its filters, its page, its scroll), and it says which one that is. Opened directly: to the list.
//
// A plain click is the browser's own Back. The address is there too, for a new tab.
import { ChevronLeftIcon } from '@heroicons/react/16/solid'
import { useState, type MouseEvent } from 'react'
import { useNavigate } from 'react-router'
import { Link } from '../catalyst/link'
import { backTo, cameFrom } from './trail'

export function BackLink({ fallback }: { fallback: string }) {
  const navigate = useNavigate()
  const [{ href, label, back }] = useState(() => backTo(cameFrom(), fallback))
  const goBack = (event: MouseEvent) => {
    if (!back || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    void navigate(-1)
  }
  return (
    <Link href={href} onClick={goBack} data-back-link
      className="inline-flex items-center gap-x-1 text-sm/6 text-zinc-500 hover:text-zinc-950 dark:text-zinc-400 dark:hover:text-white">
      <ChevronLeftIcon aria-hidden="true" className="size-4" />
      {label}
    </Link>
  )
}
