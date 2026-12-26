// A month view: six weeks, Monday first. Adapted from Tailwind Plus, "Calendars: month view" (see NOTICE.md),
// in Catalyst's palette. On a large screen, a grid whose cells list their entries, with an eighth column for the
// week (its totals); on a small one, the block's small form: a grid of days with a dot per entry, and the chosen
// day's list below it (the page renders that list). The data comes in as props: the server built the weeks, so
// nothing here works out a day.
import { ChevronLeftIcon, ChevronRightIcon } from '@heroicons/react/20/solid'
import clsx from 'clsx'
import type { ReactNode } from 'react'
import { Link } from '../catalyst/link'

/** One day of the grid. */
export type MonthCell = {
  key: string // the day, "2026-03-05"
  number: string // its day of the month, "5"
  label: string // the day for a screen reader, "Thu 5 Mar 2026"
  inMonth: boolean
  today: boolean
  selected: boolean // the day whose list shows below the grid
  entries: { key: string; content: ReactNode }[] // a line each in the large grid
  dots: { key: string; className: string }[] // a dot each in the small grid
}

export type MonthRow = { key: string; cells: MonthCell[]; aside: ReactNode }

/** Lines a cell shows: all when they fit, else one less and a "+ N more" that chooses the day. */
export const CELL_LINES = 3
const DOTS = 4 // dots a small cell shows (more would break its row)
const WEEKDAYS = [['M', 'on'], ['T', 'ue'], ['W', 'ed'], ['T', 'hu'], ['F', 'ri'], ['S', 'at'], ['S', 'un']]

/** The month's name and its navigation: links, so the month is in the address. `pickers`: the page's own choices
 * of a month, next to the links. */
export function MonthNav({ title, prevHref, nextHref, currentHref, pickers }: {
  title: ReactNode
  prevHref: string | null
  nextHref: string | null
  currentHref: string
  pickers?: ReactNode
}) {
  const arrow = 'flex h-9 w-10 items-center justify-center text-zinc-500 hover:bg-zinc-950/5 hover:text-zinc-950 dark:text-zinc-400 dark:hover:bg-white/10 dark:hover:text-white'
  const gone = 'flex h-9 w-10 items-center justify-center text-zinc-300 dark:text-zinc-600'
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-3">
      <h1 className="text-2xl/8 font-semibold whitespace-nowrap text-zinc-950 sm:text-xl/8 dark:text-white">{title}</h1>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
      {pickers}
      <nav aria-label="Months" className="flex items-stretch rounded-lg bg-white shadow-xs ring-1 ring-zinc-950/10 dark:bg-white/5 dark:ring-white/10">
        {prevHref === null ? (
          <span className={clsx(gone, 'rounded-l-lg')} aria-hidden="true"><ChevronLeftIcon className="size-5" /></span>
        ) : (
          <Link href={prevHref} aria-label="Previous month" data-month-nav="prev" className={clsx(arrow, 'rounded-l-lg')}>
            <ChevronLeftIcon aria-hidden="true" className="size-5" />
          </Link>
        )}
        <Link
          href={currentHref}
          data-month-nav="current"
          className="flex items-center border-x border-zinc-950/10 px-3.5 text-sm font-semibold whitespace-nowrap text-zinc-950 hover:bg-zinc-950/5 dark:border-white/10 dark:text-white dark:hover:bg-white/10"
        >
          This month
        </Link>
        {nextHref === null ? (
          <span className={clsx(gone, 'rounded-r-lg')} aria-hidden="true"><ChevronRightIcon className="size-5" /></span>
        ) : (
          <Link href={nextHref} aria-label="Next month" data-month-nav="next" className={clsx(arrow, 'rounded-r-lg')}>
            <ChevronRightIcon aria-hidden="true" className="size-5" />
          </Link>
        )}
      </nav>
      </div>
    </div>
  )
}

function DayNumber({ cell, className }: { cell: MonthCell; className?: string }) {
  return (
    <time
      dateTime={cell.key}
      className={clsx(
        className,
        'flex size-6 items-center justify-center rounded-full',
        cell.today && 'bg-zinc-950 font-semibold text-white dark:bg-white dark:text-zinc-950',
        !cell.today && !cell.inMonth && 'opacity-60'
      )}
    >
      {cell.number}
    </time>
  )
}

/** The six weeks. `onChoose(day)`: a day was chosen (its "+ N more" on a large screen, the day on a small one). */
export function MonthView({ rows, onChoose, asideLabel }: {
  rows: MonthRow[]
  onChoose: (day: string) => void
  asideLabel: string // the eighth column's heading, "Week"
}) {
  return (
    <div className="overflow-hidden rounded-lg shadow-xs ring-1 ring-zinc-950/10 dark:ring-white/10" data-month-view>
      <div className="grid grid-cols-7 gap-px border-b border-zinc-950/10 bg-zinc-950/10 text-center text-xs/6 font-semibold text-zinc-700 lg:grid-cols-8 dark:border-white/10 dark:bg-white/10 dark:text-zinc-300">
        {WEEKDAYS.map(([first, rest], n) => (
          <div key={n} className="flex justify-center bg-white py-2 dark:bg-zinc-900">
            <span>{first}</span>
            <span className="sr-only sm:not-sr-only">{rest}</span>
          </div>
        ))}
        <div className="hidden justify-center bg-zinc-50 py-2 lg:flex dark:bg-zinc-800">{asideLabel}</div>
      </div>
      {/* The large grid: each cell lists its entries; the eighth column is the week's. */}
      <div className="hidden bg-zinc-950/10 text-xs/5 text-zinc-700 lg:grid lg:grid-cols-8 lg:gap-px dark:bg-white/10 dark:text-zinc-300">
        {rows.map((row) => [
          ...row.cells.map((cell) => {
            const fits = cell.entries.length <= CELL_LINES
            const shown = fits ? cell.entries : cell.entries.slice(0, CELL_LINES - 1)
            return (
              <div
                key={cell.key}
                data-day={cell.key}
                data-in-month={cell.inMonth ? '' : undefined}
                data-today={cell.today ? '' : undefined}
                className={clsx(
                  'relative min-h-28 min-w-0 px-2 py-2',
                  cell.inMonth ? 'bg-white dark:bg-zinc-900' : 'bg-zinc-50 text-zinc-500 dark:bg-zinc-800/60 dark:text-zinc-400'
                )}
              >
                <DayNumber cell={cell} />
                {cell.entries.length > 0 && (
                  <ol className="mt-1 space-y-0.5">
                    {shown.map((entry) => (
                      <li key={entry.key} className="min-w-0">{entry.content}</li>
                    ))}
                    {!fits && (
                      <li>
                        <button
                          type="button"
                          onClick={() => onChoose(cell.key)}
                          data-more={cell.key}
                          className="text-zinc-500 hover:text-zinc-950 hover:underline dark:text-zinc-400 dark:hover:text-white"
                        >
                          + {cell.entries.length - shown.length} more
                        </button>
                      </li>
                    )}
                  </ol>
                )}
              </div>
            )
          }),
          <div key={`${row.key}-aside`} data-week={row.key} className="min-h-28 min-w-0 bg-zinc-50 px-2 py-2 dark:bg-zinc-800">
            {row.aside}
          </div>,
        ])}
      </div>
      {/* The small grid: a dot per entry; a tap chooses the day, whose list the page shows below. */}
      <div className="isolate grid grid-cols-7 gap-px bg-zinc-950/10 text-xs lg:hidden dark:bg-white/10">
        {rows.flatMap((row) => row.cells).map((cell) => (
          <button
            key={cell.key}
            type="button"
            onClick={() => onChoose(cell.key)}
            aria-pressed={cell.selected}
            data-today={cell.today ? '' : undefined}
            aria-label={`${cell.label}, ${cell.dots.length} ${cell.dots.length === 1 ? 'workout' : 'workouts'}`}
            data-day={cell.key}
            className={clsx(
              'relative flex h-14 min-w-0 flex-col px-2 py-1.5 focus:z-10',
              cell.inMonth ? 'bg-white text-zinc-950 dark:bg-zinc-900 dark:text-white' : 'bg-zinc-50 text-zinc-500 dark:bg-zinc-800/60 dark:text-zinc-400',
              cell.selected && 'font-semibold ring-2 ring-zinc-950 ring-inset dark:ring-white'
            )}
          >
            <DayNumber cell={cell} className="ml-auto" />
            {cell.dots.length > 0 && (
              <span className="-mx-0.5 mt-auto flex flex-wrap-reverse overflow-hidden" aria-hidden="true">
                {cell.dots.slice(0, DOTS).map((dot) => (
                  <span key={dot.key} className={clsx('mx-0.5 mb-0.5 size-1.5 rounded-full', dot.className)} />
                ))}
              </span>
            )}
          </button>
        ))}
      </div>
    </div>
  )
}
