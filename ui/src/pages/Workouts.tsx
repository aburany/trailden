// Workouts: the list, newest first, a page at a time (step 7a). Every number is the server's cleaned one; a
// workout still being worked out is pending, with no numbers. A workout without a file (entered by hand) is marked
// so, with the numbers its list gave. The page is in the address (`/workouts?page=2`),
// with absolute links, so a page can be bookmarked and the back button works.
import { ChevronRightIcon, QueueListIcon } from '@heroicons/react/20/solid'
import { useSearchParams } from 'react-router'
import { useMe } from '../api/me'
import { useWorkouts, type Workout } from '../api/workouts'
import { EmptyState } from '../blocks/empty-state'
import { StackedList, StackedListItem, StackedListLink } from '../blocks/stacked-list'
import { Badge } from '../catalyst/badge'
import { Heading } from '../catalyst/heading'
import { Pagination, PaginationList, PaginationNext, PaginationPrevious } from '../catalyst/pagination'
import { Text, TextLink } from '../catalyst/text'
import { NONE, duration, formatDay, km, metres, points, wallClock } from '../format/units'
import { ENTERED_BY_HAND, SPORTS, rateLabel, rateText, workoutName } from '../sport'
import { Problem } from './Problem'

export const PAGE_SIZE = 25
// The furthest page the address may ask for: the API takes offsets up to a million (api/workouts.py).
export const MAX_PAGE = Math.floor(1_000_000 / PAGE_SIZE)

/** The page the address asks for: a whole number from 1; anything else (abc, 0, -1, 1.5, a huge one) is 1. */
export function pageNumber(text: string | null): number {
  if (text === null || !/^[1-9][0-9]{0,5}$/.test(text)) return 1
  const page = Number(text)
  return page <= MAX_PAGE ? page : 1
}

export function pageHref(page: number): string {
  return page <= 1 ? '/workouts' : `/workouts?page=${page}`
}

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

export default function Workouts() {
  const [params] = useSearchParams()
  const page = pageNumber(params.get('page'))
  const me = useMe()
  const list = useWorkouts((page - 1) * PAGE_SIZE, PAGE_SIZE)
  const count = me.data?.counts.workouts
  const pages = count === undefined ? null : Math.max(1, Math.ceil(count / PAGE_SIZE))

  let body
  if (list.isPending) {
    body = <Text className="mt-8">Loading…</Text>
  } else if (list.isError) {
    body = <div className="mt-8"><Problem error={list.error} retry={() => void list.refetch()} /></div>
  } else if (list.data.items.length === 0 && page === 1) {
    body = (
      <EmptyState icon={QueueListIcon} title="No workouts yet" className="mt-8" data-empty="workouts">
        Workouts appear here once files are imported and processed.
        {me.data !== undefined && me.data.counts.files_waiting > 0
          && ` ${me.data.counts.files_waiting} file(s) are waiting for the worker.`}
      </EmptyState>
    )
  } else if (list.data.items.length === 0) {
    body = (
      <EmptyState icon={QueueListIcon} title={`Nothing on page ${page}`} className="mt-8" data-empty="page">
        The list has fewer pages. <TextLink href={pageHref(1)}>Go to the first page</TextLink>.
      </EmptyState>
    )
  } else {
    const { items, next_offset } = list.data
    body = (
      <>
        <div className="mt-8"><Header /></div>
        <StackedList className="mt-2" data-workouts-page={page}>
          {items.map((workout) => <Row key={workout.id} workout={workout} />)}
        </StackedList>
        <Pagination className="mt-6">
          <PaginationPrevious href={page > 1 ? pageHref(page - 1) : null} />
          <PaginationList>
            <span className="px-3.5 text-sm/6 text-zinc-500 dark:text-zinc-400" data-page-label>
              Page {page}{pages !== null && page <= pages ? ` of ${pages}` : ''}
            </span>
          </PaginationList>
          <PaginationNext href={next_offset !== null ? pageHref(page + 1) : null} />
        </Pagination>
      </>
    )
  }
  return (
    <>
      <Heading>Workouts</Heading>
      {count !== undefined && count > 0 && <Text className="mt-1">{count} in all, newest first.</Text>}
      {body}
    </>
  )
}
