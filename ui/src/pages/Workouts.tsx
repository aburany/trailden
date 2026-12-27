// Workouts: the list, newest first, a page at a time (step 7a). Every number is the server's cleaned one; a
// workout still being worked out is pending, with no numbers. A workout without a file (entered by hand) is marked
// so, with the numbers its list gave; one he marked "Not training" too, with no load.
//
// The year ("All years", or one that has workouts: page fixes, S5), the sport, the words looked for in the names and the
// page are in the address (`/workouts?year=2025&sport=run&name=loop&page=2`), with absolute links, so a view can be
// bookmarked and the back button works. The search asks the server when it is sent (Enter, or its button), never
// at each letter; clearing it shows the whole list again. Any page can be chosen from the list of pages (B7).
import { ChevronDoubleLeftIcon, ChevronDoubleRightIcon } from '@heroicons/react/16/solid'
import { ChevronRightIcon, QueueListIcon } from '@heroicons/react/20/solid'
import { useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import { useMe } from '../api/me'
import { NAME_MAX, PAGE_SIZE, WHOLE_LIST, lastPage, listHref, listView, useWorkouts, type ListView, type Workout } from '../api/workouts'
import { EmptyState } from '../blocks/empty-state'
import { StackedList, StackedListItem, StackedListLink } from '../blocks/stacked-list'
import { Badge } from '../catalyst/badge'
import { Button } from '../catalyst/button'
import { Field, Label } from '../catalyst/fieldset'
import { Heading } from '../catalyst/heading'
import { Input } from '../catalyst/input'
import { Pagination, PaginationNext, PaginationPrevious } from '../catalyst/pagination'
import { Select } from '../catalyst/select'
import { Text, TextLink } from '../catalyst/text'
import { NONE, duration, formatDay, km, metres, points, wallClock } from '../format/units'
import { listText } from '../filterText'
import { ENTERED_BY_HAND, NOT_TRAINING, SPORTS, rateLabel, rateText, workoutName, type Sport } from '../sport'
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
  // [label, value, a word with it on a phone, where no header names the column]
  const cells: [string, string, string][] = [
    ['Distance', distance, ''],
    ['Moving time', duration(workout.moving_s), ''],
    [rate || 'Pace or speed', rate ? rateText(workout.sport, workout.avg_speed_mps) : NONE, ''],
    ['Climb', metres(workout.climb_m), ' up'],
    ['Load', points(workout.load_points), 'Load '],
  ]
  return (
    <dl className={`flex flex-wrap gap-x-3 gap-y-0.5 lg:grid lg:gap-x-3 lg:text-right ${COLUMNS}`}>
      {cells.map(([label, value, word]) => (
        // On a phone a number the workout doesn't have is left out; on a large screen its column says "–".
        <div key={label} className={value === NONE ? 'min-w-0 max-lg:hidden' : 'min-w-0'}>
          <dt className="sr-only">{label}</dt>
          <dd className="truncate text-sm/6 text-zinc-700 tabular-nums lg:font-medium lg:text-zinc-950 dark:text-zinc-300 lg:dark:text-white">
            {word === ' up' ? value : null}
            {word && <span className="text-zinc-500 lg:hidden dark:text-zinc-400">{word}</span>}
            {word === ' up' ? null : value}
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
            {workout.not_training && <Badge color="zinc" data-not-training-badge="">{NOT_TRAINING}</Badge>}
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
      <span>Moving time</span>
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

/** The search in the names. What is typed is the form's own until it is sent. */
function NameSearch({ view, go }: { view: ListView; go: (change: Partial<ListView>) => void }) {
  const [typed, setTyped] = useState(view.name)
  const [followed, setFollowed] = useState(view.name)
  // Another search in the address (Back, a link): the field follows. Never by a new form: the focus would be gone.
  if (followed !== view.name) {
    setFollowed(view.name)
    if (typed.trim() !== view.name) setTyped(view.name)
  }
  return (
    <form role="search" data-name-search="" className="w-full sm:w-72" onSubmit={(event) => {
      event.preventDefault()
      go({ name: typed.trim() })
    }}>
      <Field>
        <Label>Name</Label>
        <div data-slot="control" className="flex gap-x-2">
          <Input type="search" name="name" value={typed} maxLength={NAME_MAX} autoComplete="off" enterKeyHint="search"
            onChange={(event) => {
              setTyped(event.target.value)
              if (event.target.value === '' && view.name !== '') go({ name: '' })
            }} />
          <Button outline type="submit">Search</Button>
        </div>
      </Field>
    </form>
  )
}

/** Any page, chosen from the list of them. */
function PageChoice({ page, pages, go }: { page: number; pages: number; go: (page: number) => void }) {
  return (
    <span className="flex items-center gap-x-2 text-sm/6 text-zinc-500 dark:text-zinc-400" data-page-label={`Page ${page} of ${pages}`}>
      <span className="max-sm:sr-only">Page</span>
      <span className="w-20">
        <Select name="page" aria-label="Page" value={String(page)} onChange={(event) => go(Number(event.target.value))}>
          {Array.from({ length: pages }, (_, i) => <option key={i} value={String(i + 1)}>{i + 1}</option>)}
        </Select>
      </span>
      <span className="whitespace-nowrap">of {pages}</span>
    </span>
  )
}

export default function Workouts() {
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const view = listView(params)
  // A choice starts the new list at its first page.
  const go = (change: Partial<ListView>) => void navigate(listHref({ ...view, page: 1, ...change }))
  const me = useMe()
  const list = useWorkouts(view)
  const data = list.data

  // What the list holds; with a choice made, of how many (`filterText.ts`), and the way back to all of them.
  const filtered = data !== undefined && (data.sport !== null || data.year !== null || data.name !== '')
  const count = data === undefined ? '' : listText({ ...data, all: me.data?.counts.workouts ?? null })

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
      <EmptyState icon={QueueListIcon} title="No such workouts" className="mt-8" data-empty="filter">
        {count} Change the choices above, or <TextLink href={listHref(WHOLE_LIST)}>show all workouts</TextLink>.
      </EmptyState>
    )
  } else if (data.items.length === 0) {
    body = (
      <EmptyState icon={QueueListIcon} title={`Nothing on page ${data.offset / PAGE_SIZE + 1}`} className="mt-8" data-empty="page">
        The list has fewer pages. <TextLink href={listHref({ ...view, page: 1 })}>Go to the first page</TextLink>.
      </EmptyState>
    )
  } else {
    // The page and the choices of the answer shown, never the new choice over the old answer while it loads.
    const page = data.offset / PAGE_SIZE + 1
    const pages = lastPage(data.total)
    const href = (to: number) => listHref({ year: data.year, sport: data.sport, name: data.name, page: to })
    body = (
      <>
        <div className="mt-8"><Header /></div>
        <StackedList className="mt-2" data-workouts-page={page}>
          {data.items.map((workout) => <Row key={workout.id} workout={workout} />)}
        </StackedList>
        <Pagination className="mt-6 items-center">
          <EndButton end="first" href={page > 1 ? href(1) : null} />
          <PaginationPrevious href={page > 1 ? href(page - 1) : null}><span className="max-sm:hidden">Previous</span></PaginationPrevious>
          <PageChoice page={page} pages={pages} go={(to) => void navigate(href(to))} />
          <PaginationNext href={page < pages ? href(page + 1) : null}><span className="max-sm:hidden">Next</span></PaginationNext>
          <EndButton end="last" href={page < pages ? href(pages) : null} />
        </Pagination>
      </>
    )
  }
  // Each year and sport that has workouts (the server's lists), and the ones the address asks for.
  const years = [...new Set([...(data?.years ?? []), ...(view.year === null ? [] : [view.year])])].sort((a, b) => b - a)
  const sports = (Object.keys(SPORTS) as Sport[]).filter((sport) => sport === view.sport || data?.sports.includes(sport))
  return (
    <div data-workouts-year={data === undefined ? '' : data.year ?? 'all'}>
      <RefreshProblem query={list} />
      <Heading>Workouts</Heading>
      {data !== undefined && data.total > 0 && (
        <Text className="mt-1" data-workouts-total={data.total}>
          {count}{filtered && <> <TextLink href={listHref(WHOLE_LIST)}>Show all workouts</TextLink></>}
        </Text>
      )}
      {years.length > 0 && (
        <div className="mt-6 flex flex-wrap items-end gap-4" data-workouts-choices="">
          <Field className="min-w-0 flex-1 sm:w-40 sm:flex-none">
            <Label>Year</Label>
            <Select name="year" value={view.year === null ? '' : String(view.year)}
              onChange={(event) => go({ year: event.target.value === '' ? null : Number(event.target.value) })}>
              <option value="">All years</option>
              {years.map((year) => <option key={year} value={String(year)}>{year}</option>)}
            </Select>
          </Field>
          <Field className="min-w-0 flex-1 sm:w-48 sm:flex-none">
            <Label>Sport</Label>
            <Select name="sport" value={view.sport ?? ''}
              onChange={(event) => go({ sport: event.target.value === '' ? null : event.target.value as Sport })}>
              <option value="">All sports</option>
              {sports.map((sport) => <option key={sport} value={sport}>{SPORTS[sport].label}</option>)}
            </Select>
          </Field>
          <NameSearch view={view} go={go} />
        </div>
      )}
      {body}
    </div>
  )
}
