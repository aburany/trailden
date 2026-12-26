// Workouts: the list, newest first, a page at a time (step 7a). Every number is the server's cleaned one; a
// workout still being worked out is pending, with no numbers. A workout without a file (entered by hand) is marked
// so, with the numbers its list gave. The year ("All years", or one that has
// workouts: page fixes, S5) and the page are in the address (`/workouts?year=2025&page=2`), with absolute links, so a
// page can be bookmarked and the back button works.
import { ChevronDoubleLeftIcon, ChevronDoubleRightIcon } from '@heroicons/react/16/solid'
import { ChevronRightIcon, QueueListIcon } from '@heroicons/react/20/solid'
import { useNavigate, useSearchParams } from 'react-router'
import { useMe } from '../api/me'
import { PAGE_SIZE, lastPage, listHref, listView, useWorkouts, type Workout } from '../api/workouts'
import { EmptyState } from '../blocks/empty-state'
import { StackedList, StackedListItem, StackedListLink } from '../blocks/stacked-list'
import { Badge } from '../catalyst/badge'
import { Button } from '../catalyst/button'
import { Field, Label } from '../catalyst/fieldset'
import { Heading } from '../catalyst/heading'
import { Pagination, PaginationList, PaginationNext, PaginationPrevious } from '../catalyst/pagination'
import { Select } from '../catalyst/select'
import { Text, TextLink } from '../catalyst/text'
import { NONE, duration, formatDay, km, metres, points, wallClock } from '../format/units'
import { ENTERED_BY_HAND, SPORTS, rateLabel, rateText, workoutName } from '../sport'
import { Problem, RefreshProblem } from './Problem'

// The numbers' columns: their widths, so a header (on a large screen) lines up with every row.
const COLUMNS = 'lg:grid-cols-[5.5rem_4.75rem_6.5rem_4rem_3.25rem]'

function Numbers({ workout }: { workout: Workout }) {
  if (workout.pending) {
    return (
      <p className="text-sm/6 text-zinc-500 lg:w-[27rem] lg:text-right dark:text-zinc-400">
        The numbers come once the workout is worked out.
      </p>
    )
  }
  const rate = rateLabel(workout.sport)
  const distance = workout.distance_m !== null && workout.distance_m > 0 ? km(workout.distance_m) : NONE
  // [label, value, a word after it on a phone, where no header names the column]
  const cells: [string, string, string][] = [
    ['Distance', distance, ''],
    ['Time', duration(workout.moving_s), ''],
    [rate || 'Pace or speed', rate ? rateText(workout.sport, workout.avg_speed_mps) : NONE, ''],
    ['Climb', metres(workout.climb_m), ' up'],
    ['Load', points(workout.load_points), ' load'],
  ]
  return (
    <dl className={`flex flex-wrap gap-x-3 gap-y-0.5 lg:grid lg:gap-x-3 lg:text-right ${COLUMNS}`}>
      {cells.map(([label, value, word]) => (
        // On a phone a number the workout doesn't have is left out; on a large screen its column says "–".
        <div key={label} className={value === NONE ? 'min-w-0 max-lg:hidden' : 'min-w-0'}>
          <dt className="sr-only">{label}</dt>
          <dd className="truncate text-sm/6 text-zinc-700 tabular-nums lg:font-medium lg:text-zinc-950 dark:text-zinc-300 lg:dark:text-white">
            {value}
            {word && <span className="text-zinc-500 lg:hidden dark:text-zinc-400">{word}</span>}
          </dd>
        </div>
      ))}
    </dl>
  )
}

function Row({ workout }: { workout: Workout }) {
  const sport = SPORTS[workout.sport]
  const name = workoutName(workout)
  return (
    <StackedListItem data-workout={workout.id} data-pending={workout.pending ? '' : undefined}>
      <div className="flex min-w-0 flex-auto flex-col gap-3 lg:flex-row lg:items-center lg:justify-between lg:gap-6">
        <div className="min-w-0 flex-auto">
          <p className="truncate text-sm/6 font-semibold text-zinc-950 dark:text-white" title={name}>
            <StackedListLink href={`/workouts/${workout.id}`}>{name}</StackedListLink>
          </p>
          <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs/5 text-zinc-500 dark:text-zinc-400">
            <Badge color={sport.badge}>{sport.label}</Badge>
            <time dateTime={workout.local_start}>
              {formatDay(workout.day)}, {wallClock(workout.local_start)}
            </time>
            {!workout.has_file && <Badge color="zinc" data-by-hand="">{ENTERED_BY_HAND}</Badge>}
            {workout.pending && <Badge color="amber">Pending</Badge>}
          </div>
        </div>
        <div className="flex-none">
          <Numbers workout={workout} />
        </div>
      </div>
      <ChevronRightIcon aria-hidden="true" className="hidden size-5 flex-none self-center text-zinc-400 lg:block" />
    </StackedListItem>
  )
}

function Header() {
  return (
    <div
      aria-hidden="true"
      className={`hidden justify-end gap-x-3 pr-[2.75rem] text-right text-xs/5 font-medium text-zinc-500 lg:grid dark:text-zinc-400 ${COLUMNS}`}
    >
      <span>Distance</span>
      <span>Time</span>
      <span>Pace or speed</span>
      <span>Climb</span>
      <span>Load</span>
    </div>
  )
}

/** The first or the last page: an icon on a phone, with its word on a larger screen. */
function EndButton({ end, href }: { end: 'first' | 'last'; href: string | null }) {
  const first = end === 'first'
  const label = first ? 'First page' : 'Last page'
  const inside = (
    <>
      {first && <ChevronDoubleLeftIcon />}
      <span className="max-sm:hidden">{first ? 'First' : 'Last'}</span>
      {!first && <ChevronDoubleRightIcon />}
    </>
  )
  return href === null
    ? <Button plain disabled aria-label={label} data-page-end={end}>{inside}</Button>
    : <Button plain href={href} aria-label={label} data-page-end={end}>{inside}</Button>
}

export default function Workouts() {
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const view = listView(params)
  const me = useMe()
  const list = useWorkouts(view)
  const data = list.data

  let body
  if (list.isPending) {
    body = <Text className="mt-8">Loading…</Text>
  } else if (data === undefined) { // only without an answer: a refresh that fails never takes the list away (C4)
    body = <div className="mt-8"><Problem error={list.error} retry={() => void list.refetch()} /></div>
  } else if (data.years.length === 0) {
    body = (
      <EmptyState icon={QueueListIcon} title="No workouts yet" className="mt-8" data-empty="workouts">
        Workouts appear here once files are imported and processed.
        {me.data !== undefined && me.data.counts.files_waiting > 0
          && ` ${me.data.counts.files_waiting} file(s) are waiting for the worker.`}
      </EmptyState>
    )
  } else if (data.total === 0) {
    body = (
      <EmptyState icon={QueueListIcon} title={`No workouts in ${data.year}`} className="mt-8" data-empty="year">
        Choose another year, or see <TextLink href={listHref({ year: null, page: 1 })}>all years</TextLink>.
      </EmptyState>
    )
  } else if (data.items.length === 0) {
    body = (
      <EmptyState icon={QueueListIcon} title={`Nothing on page ${data.offset / PAGE_SIZE + 1}`} className="mt-8" data-empty="page">
        The list has fewer pages. <TextLink href={listHref({ year: data.year, page: 1 })}>Go to the first page</TextLink>.
      </EmptyState>
    )
  } else {
    // The page and the year of the answer shown, never the new choice over the old answer while it loads.
    const page = data.offset / PAGE_SIZE + 1
    const pages = lastPage(data.total)
    const href = (to: number) => listHref({ year: data.year, page: to })
    body = (
      <>
        <div className="mt-8"><Header /></div>
        <StackedList className="mt-2" data-workouts-page={page}>
          {data.items.map((workout) => <Row key={workout.id} workout={workout} />)}
        </StackedList>
        <Pagination className="mt-6">
          <EndButton end="first" href={page > 1 ? href(1) : null} />
          <PaginationPrevious href={page > 1 ? href(page - 1) : null} />
          <PaginationList>
            <span className="px-3.5 text-sm/6 text-zinc-500 dark:text-zinc-400" data-page-label>
              Page {page} of {pages}
            </span>
          </PaginationList>
          <PaginationNext href={page < pages ? href(page + 1) : null} />
          <EndButton end="last" href={page < pages ? href(pages) : null} />
        </Pagination>
      </>
    )
  }
  // Each year that has workouts (the server's list), and the one the address asks for.
  const years = [...new Set([...(data?.years ?? []), ...(view.year === null ? [] : [view.year])])].sort((a, b) => b - a)
  return (
    <div data-workouts-year={data === undefined ? '' : data.year ?? 'all'}>
      <RefreshProblem query={list} />
      <Heading>Workouts</Heading>
      {data !== undefined && data.total > 0 && (
        <Text className="mt-1" data-workouts-total={data.total}>
          {data.total} {data.year === null ? 'in all' : `in ${data.year}`}, newest first.
        </Text>
      )}
      {years.length > 0 && (
        <Field className="mt-6 w-full sm:w-48">
          <Label>Year</Label>
          <Select name="year" value={view.year === null ? '' : String(view.year)}
            onChange={(event) => void navigate(listHref({ year: event.target.value === '' ? null : Number(event.target.value), page: 1 }))}>
            <option value="">All years</option>
            {years.map((year) => <option key={year} value={String(year)}>{year}</option>)}
          </Select>
        </Field>
      )}
      {body}
    </div>
  )
}
