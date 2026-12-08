// A row of joined choices, each a link (the choice is in the page's address), the chosen one marked. Adapted from
// Tailwind Plus, "Button groups: basic" (see NOTICE.md): links instead of buttons (Catalyst's Link: the app's
// own navigation, absolute addresses), the chosen one filled and `aria-current`, Catalyst's palette.
import clsx from 'clsx'
import { Link } from '../catalyst/link'

export type Choice = { key: string; label: string; href: string }

export function ButtonGroup({ choices, chosen, label, className, ...data }: {
  choices: Choice[]
  chosen: string
  label: string
  className?: string
} & { [key: `data-${string}`]: string }) {
  return (
    <nav aria-label={label} className={clsx(className, 'isolate inline-flex rounded-lg shadow-xs dark:shadow-none')} {...data}>
      {choices.map((choice, i) => {
        const current = choice.key === chosen
        return (
          <Link
            key={choice.key}
            href={choice.href}
            aria-current={current ? 'true' : undefined}
            data-choice={choice.key}
            className={clsx(
              'relative inline-flex items-center px-3 py-2 text-sm/6 font-semibold ring-1 ring-inset focus:z-10',
              i === 0 ? 'rounded-l-lg' : '-ml-px',
              i === choices.length - 1 && 'rounded-r-lg',
              current
                ? 'z-10 bg-zinc-900 text-white ring-zinc-900 dark:bg-white dark:text-zinc-900 dark:ring-white'
                : 'bg-white text-zinc-950 ring-zinc-950/15 hover:bg-zinc-50 dark:bg-white/5 dark:text-white dark:ring-white/15 dark:hover:bg-white/10',
            )}
          >
            {choice.label}
          </Link>
        )
      })}
    </nav>
  )
}
