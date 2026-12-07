// A stacked list: rows divided by a line, each row a link over its whole width. Adapted from Tailwind Plus,
// "Stacked lists: with links" (see NOTICE.md), in Catalyst's palette.
import clsx from 'clsx'
import type { ComponentPropsWithoutRef, ReactNode } from 'react'
import { Link } from '../catalyst/link'

export function StackedList({ className, ...props }: ComponentPropsWithoutRef<'ul'>) {
  return <ul role="list" {...props} className={clsx(className, 'divide-y divide-zinc-950/5 dark:divide-white/5')} />
}

export function StackedListItem({ className, ...props }: ComponentPropsWithoutRef<'li'>) {
  return (
    <li
      {...props}
      className={clsx(
        className,
        'relative -mx-2 flex min-w-0 gap-x-6 rounded-lg px-2 py-4 hover:bg-zinc-950/2.5 dark:hover:bg-white/2.5'
      )}
    />
  )
}

/** The row's link: its text is the row's title, and an empty box over the whole row makes all of it the link. */
export function StackedListLink({ href, className, children }: { href: string; className?: string; children: ReactNode }) {
  return (
    <Link href={href} className={clsx(className, 'focus:outline-hidden')}>
      <span aria-hidden="true" className="absolute inset-0 rounded-lg focus-visible:outline-2" />
      {children}
    </Link>
  )
}
