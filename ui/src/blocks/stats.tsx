// A row of numbers with their names. Adapted from Tailwind Plus, "Stats: simple" (see NOTICE.md): the cells come
// in as props, Catalyst's palette, and rows that wrap and fill their width (as many cells a row as fit, at least
// 8.5rem each: two on a phone), so a count that doesn't divide leaves no empty cell. Seven or eight cells are wider
// from a tablet up: four and the rest in a second row, never six and one alone across the whole width. A cell may
// have a line under its number (`note`: Home's "usually 45").
import clsx from 'clsx'

export type Stat = { name: string; value: string; key: string; note?: string }

export function Stats({ stats, className, ...data }: { stats: Stat[]; className?: string } & {
  [key: `data-${string}`]: string
}) {
  const cell = stats.length === 7 || stats.length === 8 ? 'flex-[1_1_8.5rem] sm:flex-[1_1_12rem]' : 'flex-[1_1_8.5rem]'
  return (
    <dl
      {...data}
      className={clsx(
        className,
        'flex flex-wrap gap-px overflow-hidden rounded-lg bg-zinc-950/5 ring-1 ring-zinc-950/5 dark:bg-white/10 dark:ring-white/10',
      )}
    >
      {stats.map((stat) => (
        <div key={stat.key} data-stat={stat.key} className={clsx(cell, 'min-w-0 bg-white px-4 py-5 sm:px-6 dark:bg-zinc-900')}>
          <dt className="text-sm/6 font-medium text-zinc-500 dark:text-zinc-400">{stat.name}</dt>
          <dd className="mt-1 truncate text-2xl/8 font-semibold tracking-tight text-zinc-950 tabular-nums dark:text-white">
            {stat.value}
          </dd>
          {stat.note !== undefined && (
            <dd data-stat-note="" className="text-sm/6 text-zinc-500 tabular-nums dark:text-zinc-400">{stat.note}</dd>
          )}
        </div>
      ))}
    </dl>
  )
}
