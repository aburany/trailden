// Something folded shut, with a line that opens it: the browser's own `details`, so it works with the keyboard and the
// page's search finds what is inside. Our own, not from Tailwind Plus.
//
// `HowItWorks` is the one way a page explains itself (ui/README.md, "How this works"): at most one short line stands
// before a page's numbers, and the rest is in here, closed at first. What he needs to read a number, and any warning
// that a number is wrong or missing, never goes in here.
import { ChevronRightIcon } from '@heroicons/react/16/solid'
import type { ReactNode } from 'react'

export function Fold({ title, className, children, open, ...data }: {
  title: ReactNode
  className?: string
  children: ReactNode
  open?: boolean // open at first
  id?: string
} & { [key: `data-${string}`]: string }) {
  return (
    <details {...data} open={open} className={className}>
      <summary className="inline-flex cursor-pointer list-none items-center gap-x-1 rounded text-sm/6 font-medium text-zinc-700 hover:text-zinc-950 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-500 dark:text-zinc-300 dark:hover:text-white [&::-webkit-details-marker]:hidden">
        <ChevronRightIcon aria-hidden="true" className="size-4 flex-none transition-transform [[open]>summary>&]:rotate-90" />
        {title}
      </summary>
      {children}
    </details>
  )
}

export function HowItWorks({ className, children }: { className?: string; children: ReactNode }) {
  return (
    <Fold title="How this works" className={className} data-how="">
      <div className="mt-2 max-w-2xl space-y-2 pl-5 text-sm/6 text-zinc-500 dark:text-zinc-400">{children}</div>
    </Fold>
  )
}
