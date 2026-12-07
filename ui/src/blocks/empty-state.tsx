// An empty state in a dashed box. Adapted from Tailwind Plus, "Empty states: with dashed border" (see NOTICE.md):
// a box with an icon, a title and a line or two, not a button.
import clsx from 'clsx'
import type { ComponentType, ReactNode, SVGProps } from 'react'

export function EmptyState({
  icon: Icon, title, children, className, ...data
}: {
  icon: ComponentType<SVGProps<SVGSVGElement>>
  title: string
  children?: ReactNode
  className?: string
} & { [key: `data-${string}`]: string }) {
  return (
    <div
      {...data}
      className={clsx(
        className,
        'rounded-lg border-2 border-dashed border-zinc-950/10 px-6 py-12 text-center dark:border-white/15'
      )}
    >
      <Icon aria-hidden="true" className="mx-auto size-10 text-zinc-400 dark:text-zinc-500" />
      <h2 className="mt-2 text-sm/6 font-semibold text-zinc-950 dark:text-white">{title}</h2>
      {children && <div className="mt-1 text-sm/6 text-zinc-500 dark:text-zinc-400">{children}</div>}
    </div>
  )
}
