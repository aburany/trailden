// Calendar: a month as six weeks, Monday first, each day with its workouts and each week with its totals (step
// 7a). The server builds the weeks and their totals (GET calendar), so the page does no day arithmetic: it shows
// what it gets. The month is in the address (`/calendar?month=2026-11`); without one, the server's today decides.
// Next to the previous and the next month, a choice of the month and of the year (page fixes, S5).
// Today is marked from `me` (the server's today). On a phone: the block's small form, a grid of days with a dot
// per workout and the chosen day's list below; on a large screen the list shows when a day's "+ N more" is chosen.
// A workout entered by hand (no file) has a hollow dot, and its badge in the day's list.
import { useEffect, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import { ApiError } from '../api/client'
import { useMe } from '../api/me'
import { calendarYears, monthOf, useCalendar, type Calendar as CalendarAnswer, type WeekTotals, type Workout } from '../api/workouts'
import { MonthNav, MonthView, type MonthRow } from '../blocks/month-view'
import { Badge } from '../catalyst/badge'
import { Heading, Subheading } from '../catalyst/heading'
import { Link } from '../catalyst/link'
import { Select } from '../catalyst/select'
import { Text, TextLink } from '../catalyst/text'
import { MONTHS, NONE, dayOfMonth, duration, formatDay, formatMonth, isMonth, km, points, wallClock } from '../format/units'
import { ENTERED_BY_HAND, SPORTS, rateText, workoutName } from '../sport'
import { Problem, RefreshProblem } from './Problem'

function monthHref(month: string | null): string | null {
  return month === null ? null : `/calendar?month=${month}`
}

/** A workout's short measure in a cell: its distance, else its time (strength, indoors); none while pending. */
function measure(workout: Workout): string {
  if (workout.pending) return 'pending'
  return workout.distance_m !== null && workout.distance_m > 0 ? km(workout.distance_m, 1) : duration(workout.moving_s)
}

/** Under the measure, in the day's list: the time when the measure is a distance, and the pace or speed. */
function details(workout: Workout): string {
  const parts = []
  if (workout.distance_m !== null && workout.distance_m > 0) parts.push(duration(workout.moving_s))
  if (SPORTS[workout.sport].rate.kind !== 'none' && workout.avg_speed_mps !== null) {
    parts.push(rateText(workout.sport, workout.avg_speed_mps))
  }
  return parts.join(' · ')
}

/** A workout's dot: its sport's colour, hollow when it was entered by hand. */
function dotOf(workout: Workout): string {
  const sport = SPORTS[workout.sport]
  return workout.has_file ? sport.dot : `bg-transparent ring-1 ring-inset ${sport.ring}`
}

/** One line of a large cell: the sport and its distance or time, a link to the workout. A workout entered by hand
 * has a hollow dot, and says so to a screen reader and in its title (the cell has no room for a badge). */
function Entry({ workout }: { workout: Workout }) {
  const sport = SPORTS[workout.sport]
  const byHand = !workout.has_file
  return (
    <Link
      href={`/workouts/${workout.id}`}
      title={byHand ? `${workoutName(workout)} (${ENTERED_BY_HAND.toLowerCase()})` : workoutName(workout)}
      data-entry={workout.id}
      data-by-hand={byHand ? '' : undefined}
      className="group flex min-w-0 items-center gap-1.5 rounded-sm hover:text-zinc-950 dark:hover:text-white"
    >
      <span aria-hidden="true" className={`size-1.5 flex-none rounded-full ${dotOf(workout)}`} />
      {byHand && <span className="sr-only">{ENTERED_BY_HAND}:</span>}
      <span className="min-w-0 truncate font-medium text-zinc-950 group-hover:underline dark:text-white">{sport.label}</span>
      <span className="ml-auto flex-none text-zinc-500 tabular-nums dark:text-zinc-400">{measure(workout)}</span>
    </Link>
  )
}

/** The week's totals, as the server summed them: what the week lists, the pending ones counted apart. */
function Totals({ totals, className }: { totals: WeekTotals; className?: string }) {
  if (totals.workouts === 0) {
    return <p className={`text-zinc-400 dark:text-zinc-500 ${className ?? ''}`} aria-label="No workouts">{NONE}</p>
  }
  const done = totals.workouts - totals.pending
  return (
    <dl className={className} data-week-totals>
      {done > 0 && (
        <>
          <dt className="sr-only">Distance</dt>
          <dd className="font-medium text-zinc-950 tabular-nums dark:text-white">{km(totals.distance_m, 1)}</dd>
          <dt className="sr-only">Moving time</dt>
          <dd className="tabular-nums">{duration(totals.moving_s)}</dd>
          <dt className="sr-only">Load</dt>
          <dd className="tabular-nums">{points(totals.load_points)} load</dd>
        </>
      )}
      {totals.pending > 0 && (
        <>
          <dt className="sr-only">Pending</dt>
          <dd className="text-amber-700 dark:text-amber-400">{totals.pending} pending</dd>
        </>
      )}
    </dl>
  )
}

/** The chosen day's workouts and its week's totals, below the grid. */
function DayPanel({ calendar, day }: { calendar: CalendarAnswer; day: string }) {
  const week = calendar.weeks.find((found) => found.days.some((d) => d.day === day))
  const workouts = week?.days.find((d) => d.day === day)?.workouts ?? []
  return (
    <section aria-label={formatDay(day)} data-day-panel={day}>
      <Subheading>{formatDay(day)}</Subheading>
      {workouts.length === 0 ? (
        <Text className="mt-2">No workouts on this day.</Text>
      ) : (
        <ol className="mt-3 divide-y divide-zinc-950/5 overflow-hidden rounded-lg bg-white text-sm shadow-xs ring-1 ring-zinc-950/10 dark:divide-white/5 dark:bg-white/5 dark:ring-white/10">
          {workouts.map((workout) => {
            const sport = SPORTS[workout.sport]
            const name = workoutName(workout)
            return (
              <li key={workout.id} className="relative flex min-w-0 items-center gap-4 p-4 hover:bg-zinc-950/2.5" data-panel-workout={workout.id}>
                <div className="min-w-0 flex-auto">
                  <p className="truncate font-semibold text-zinc-950 dark:text-white" title={name}>
                    <Link href={`/workouts/${workout.id}`}>
                      <span aria-hidden="true" className="absolute inset-0" />
                      {name}
                    </Link>
                  </p>
                  <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs/5 text-zinc-500 dark:text-zinc-400">
                    <Badge color={sport.badge}>{sport.label}</Badge>
                    <time dateTime={workout.local_start}>{wallClock(workout.local_start)}</time>
                    {!workout.has_file && <Badge color="zinc" data-by-hand="">{ENTERED_BY_HAND}</Badge>}
                    {workout.pending && <Badge color="amber">Pending</Badge>}
                  </div>
                </div>
                {!workout.pending && (
                  <div className="flex-none text-right text-xs/5 text-zinc-500 tabular-nums dark:text-zinc-400">
                    <p className="text-sm/6 font-medium text-zinc-950 dark:text-white">{measure(workout)}</p>
                    <p>{details(workout)}</p>
                  </div>
                )}
              </li>
            )
          })}
        </ol>
      )}
      {week && (
        <div className="mt-3 flex flex-wrap items-baseline gap-x-2 text-xs/5 text-zinc-500 dark:text-zinc-400">
          <span>Week of {formatDay(week.start)}:</span>
          <Totals totals={week.totals} className="flex flex-wrap gap-x-2" />
        </div>
      )}
    </section>
  )
}

/** The day whose list shows on a phone before one is chosen: today when it is in this month, else the month's
 * first day with a workout, else its first day. */
function firstShown(calendar: CalendarAnswer, today: string): string {
  const days = calendar.weeks.flatMap((week) => week.days).filter((d) => d.in_month)
  if (days.some((d) => d.day === today)) return today
  return (days.find((d) => d.workouts.length > 0) ?? days[0]).day
}

/** The month and the year of the calendar, each a choice (page fixes, S5): any month of any year from the first
 * workout's on, one without workouts too. `month`: the one asked for ("2025-03"), shown at once. */
function MonthPickers({ month, years }: { month: string; years: number[] }) {
  const navigate = useNavigate()
  const [year, number] = [Number(month.slice(0, 4)), Number(month.slice(5))]
  const go = (toYear: number, toMonth: number) => void navigate(`/calendar?month=${monthOf(toYear, toMonth)}`)
  return (
    <div className="flex gap-x-2" data-month-pickers="">
      <div className="w-36">
        <Select name="month" aria-label="Month" value={String(number)}
          onChange={(event) => go(year, Number(event.target.value))}>
          {MONTHS.map((name, i) => <option key={name} value={String(i + 1)}>{name}</option>)}
        </Select>
      </div>
      <div className="w-24">
        <Select name="year" aria-label="Year" value={String(year)}
          onChange={(event) => go(Number(event.target.value), number)}>
          {years.map((option) => <option key={option} value={String(option)}>{option}</option>)}
        </Select>
      </div>
    </div>
  )
}

function Month({ calendar, today, empty }: { calendar: CalendarAnswer; today: string; empty: boolean }) {
  const [chosen, setChosen] = useState<string | null>(null)
  const panel = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (chosen !== null) panel.current?.scrollIntoView({ block: 'nearest' })
  }, [chosen])
  const selected = chosen ?? firstShown(calendar, today)
  const rows: MonthRow[] = calendar.weeks.map((week) => ({
    key: week.start,
    cells: week.days.map((day) => ({
      key: day.day,
      number: dayOfMonth(day.day),
      label: formatDay(day.day),
      inMonth: day.in_month,
      today: day.day === today,
      selected: day.day === selected,
      entries: day.workouts.map((workout) => ({ key: String(workout.id), content: <Entry workout={workout} /> })),
      dots: day.workouts.map((workout) => ({ key: String(workout.id), className: dotOf(workout) })),
    })),
    aside: <Totals totals={week.totals} />,
  }))
  return (
    <>
      {empty && (
        <Text className="mt-2" data-empty="calendar">
          No workouts yet: they appear here once files are imported and processed.
        </Text>
      )}
      <div className="mt-6" data-calendar={calendar.month}>
        <MonthView rows={rows} onChoose={setChosen} asideLabel="Week" />
      </div>
      <div ref={panel} className={`mt-6 ${chosen === null ? 'lg:hidden' : ''}`}>
        <DayPanel calendar={calendar} day={selected} />
      </div>
    </>
  )
}

export default function Calendar() {
  const [params] = useSearchParams()
  const asked = params.get('month')
  const me = useMe()
  const valid = asked === null || isMonth(asked)
  const calendar = useCalendar(valid ? asked : null, valid)
  const back = <Text className="mt-2"><TextLink href="/calendar">Go to this month</TextLink></Text>
  if (!valid) {
    return (
      <>
        <Heading>Calendar</Heading>
        <Text className="mt-4" data-problem="month">That isn&apos;t a month: the address wants one like 2026-11.</Text>
        {back}
      </>
    )
  }
  if (calendar.isPending || me.isPending) return <Text>Loading…</Text>
  if (calendar.data === undefined) { // only without an answer: a refresh that fails never takes the month away (C4)
    const refused = calendar.error instanceof ApiError && calendar.error.code === 'month_refused'
    return (
      <>
        <Heading>Calendar</Heading>
        <div className="mt-4">
          {refused
            ? <Text data-problem="month">The calendar has no such month.</Text>
            : <Problem error={calendar.error} retry={() => void calendar.refetch()} />}
        </div>
        {back}
      </>
    )
  }
  const today = me.data?.today ?? calendar.data.today
  const { month, prev, next } = calendar.data
  const shown = asked ?? month // the choices show the month asked for at once, the page once it is there
  const years = calendarYears(me.data?.first_workout_day ?? null, me.data?.last_workout_day ?? null, today, shown)
  return (
    <>
      <RefreshProblem query={calendar} />
      <MonthNav
        title={formatMonth(month)}
        prevHref={monthHref(prev)}
        nextHref={monthHref(next)}
        currentHref="/calendar"
        pickers={<MonthPickers month={shown} years={years} />}
      />
      <Month key={month} calendar={calendar.data} today={today} empty={me.data?.counts.workouts === 0} />
    </>
  )
}
