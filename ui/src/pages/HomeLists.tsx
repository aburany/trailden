// Home's lists: the notes that need him, the latest workouts, the records of the last 30 days, and the streak with its
// four weeks of days.
import type { HomeAnswer, HomeDay, HomeMilestone, HomeProgress, HomeRecordWorkout } from '../api/home'
import type { Workout } from '../api/workouts'
import { SportMark } from '../blocks/sport-mark'
import { StackedList, StackedListItem, StackedListLink } from '../blocks/stacked-list'
import { Badge } from '../catalyst/badge'
import { Subheading } from '../catalyst/heading'
import { Text, TextLink } from '../catalyst/text'
import { dayOfMonth, duration, formatDay, km, points } from '../format/units'
import { reachedText } from '../milestones'
import { clocksValue, effortName } from '../records'
import { ENTERED_BY_HAND, NOT_TRAINING, SPORTS, workoutName } from '../sport'
import { plural, recordText, streakText, type HomeNote } from './homeText'

const NEEDS_A_LOOK = 'Needs a look'
const TITLE = 'truncate text-sm/6 font-semibold text-zinc-950 dark:text-white'
const SMALL = 'text-xs/5 text-zinc-500 dark:text-zinc-400'
const RIGHT = 'flex-none text-right text-sm/6 text-zinc-950 tabular-nums dark:text-white'

/** The sports that have a word on the page "Progress" now, a line each; mostly there is none, and nothing shows. */
export function ProgressLines({ lines }: { lines: HomeProgress[] }) {
  if (lines.length === 0) return null
  return (
    <section aria-labelledby="progress-heading" data-home="progress">
      <Subheading id="progress-heading">Progress</Subheading>
      <ul className="mt-2 space-y-1">
        {lines.map(({ sport, words }) => (
          <li key={sport} className="flex items-center gap-x-2 text-sm/6 text-zinc-950 dark:text-white" data-progress-line={sport}>
            <SportMark sport={sport} />
            <span>{SPORTS[sport].label}: {words}</span>
          </li>
        ))}
      </ul>
      <Text className="mt-2"><TextLink href="/progress">Over time</TextLink></Text>
    </section>
  )
}

/** A workout with its day and its size. `sport`: with its sport's badge. */
export function WorkoutRow({ workout, sport = true }: { workout: Workout; sport?: boolean }) {
  const name = workoutName(workout)
  return (
    <StackedListItem className="justify-between !py-3" data-workout={workout.id} data-pending={workout.pending ? '' : undefined}>
      <div className="min-w-0">
        <p className={TITLE} title={name}><StackedListLink href={`/workouts/${workout.id}`}>{name}</StackedListLink></p>
        <p className={`mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-1 ${SMALL}`}>
          {sport && <Badge color={SPORTS[workout.sport].badge}>{SPORTS[workout.sport].label}</Badge>}
          <time dateTime={workout.local_start}>{formatDay(workout.day)}</time>
          {!workout.has_file && <Badge color="zinc" data-by-hand="">{ENTERED_BY_HAND}</Badge>}
          {workout.not_training && <Badge color="zinc" data-not-training-badge="">{NOT_TRAINING}</Badge>}
        </p>
      </div>
      {workout.pending ? <div className="flex-none"><Badge color="amber">Pending</Badge></div> : (
        <div className={RIGHT}>
          <p>{workout.distance_m !== null && workout.distance_m > 0 ? km(workout.distance_m) : duration(workout.moving_s)}</p>
          <p className={SMALL}>{workout.not_training ? 'not counted' : `Load ${points(workout.load_points)}`}</p>
        </div>
      )}
    </StackedListItem>
  )
}

/** The round numbers reached in the last days, a line each with a link to the workout that reached it. Mostly there is
 * none, and nothing shows. */
export function MilestoneLines({ reached, days }: { reached: HomeMilestone[]; days: number }) {
  if (reached.length === 0) return null
  return (
    <section aria-labelledby="milestones-heading" data-home="milestones">
      <Subheading id="milestones-heading">Milestones of the last {days} days</Subheading>
      <ul className="mt-2 space-y-1">
        {reached.map(({ sport, measure, goal, name, day, workout_id }) => (
          <li key={`${sport ?? 'all'}-${measure}`} className="flex items-baseline gap-x-2 text-sm/6 text-zinc-950 dark:text-white"
            data-home-milestone={`${sport ?? 'all'}:${measure}:${goal}`}>
            {sport !== null && <span className="flex-none"><SportMark sport={sport} /></span>}
            <span>
              {sport === null ? 'All sports' : SPORTS[sport].label}: {reachedText(measure, goal, name)},{' '}
              <TextLink href={`/workouts/${workout_id}`} className="whitespace-nowrap">{formatDay(day)}</TextLink>
            </span>
          </li>
        ))}
      </ul>
      <Text className="mt-2"><TextLink href="/records">All milestones</TextLink></Text>
    </section>
  )
}

export function LatestWorkouts({ workouts }: { workouts: Workout[] }) {
  return (
    <section aria-labelledby="latest-heading" data-home="latest">
      <Subheading id="latest-heading">Latest workouts</Subheading>
      <StackedList className="mt-1">
        {workouts.map((workout) => <WorkoutRow key={workout.id} workout={workout} />)}
      </StackedList>
      <Text className="mt-2"><TextLink href="/workouts">All workouts</TextLink></Text>
    </section>
  )
}

/** A workout and its most telling record (the server's choice), with how many more it holds. */
function RecordItem({ row }: { row: HomeRecordWorkout }) {
  const { workout, best, others } = row
  const name = workoutName(workout)
  return (
    <StackedListItem className="flex-col !gap-0 !py-3" data-record-workout={workout.id} data-record={best.effort} data-record-others={others}>
      <p className={TITLE} title={name}><StackedListLink href={`/workouts/${workout.id}`}>{name}</StackedListLink></p>
      <p className={`mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-1 ${SMALL}`}>
        <Badge color={SPORTS[best.sport].badge}>{SPORTS[best.sport].label}</Badge>
        <time dateTime={best.day}>{formatDay(best.day)}</time>
        {row.to_check && <Badge color="amber" data-record-to-check="">To check</Badge>}
      </p>
      <p className="mt-1.5 text-sm/6 text-zinc-950 dark:text-white">
        {effortName(best.effort)}: <span className="font-semibold tabular-nums">{clocksValue(best)}</span>
      </p>
      <p className={SMALL} data-record-better="">{recordText(best, others)}</p>
    </StackedListItem>
  )
}

export function NewRecords({ rows, more, days }: { rows: HomeRecordWorkout[]; more: number; days: number }) {
  if (rows.length === 0) return null
  return (
    <section aria-labelledby="records-heading" data-home="records">
      <Subheading id="records-heading">Records of the last {days} days</Subheading>
      <StackedList className="mt-1">
        {rows.map((row) => <RecordItem key={row.workout.id} row={row} />)}
      </StackedList>
      <Text className="mt-2">
        {more > 0 && `And ${plural(more, 'more workout')}. `}
        <TextLink href="/records">All records</TextLink>
      </Text>
    </section>
  )
}

const SQUARE: Record<'counts' | 'some' | 'none' | 'ahead', string> = {
  counts: 'bg-zinc-800 text-white dark:bg-zinc-200 dark:text-zinc-950',
  some: 'bg-zinc-950/10 text-zinc-950 dark:bg-white/20 dark:text-white',
  none: 'text-zinc-500 inset-ring inset-ring-zinc-950/10 dark:text-zinc-400 dark:inset-ring-white/15',
  ahead: 'text-zinc-400 dark:text-zinc-600',
}

function stateOf(day: HomeDay, today: string): { state: keyof typeof SQUARE; words: string } {
  if (day.counts) return { state: 'counts', words: plural(day.workouts, 'workout') }
  if (day.pending > 0) return { state: 'some', words: `${plural(day.workouts, 'workout')}, still being worked out` }
  if (day.workouts > 0) return { state: 'some', words: `${plural(day.workouts, 'workout')}, under 10 minutes` }
  if (day.not_training > 0) return { state: 'none', words: `${plural(day.not_training, 'workout')}, not training: not counted` }
  return day.day > today ? { state: 'ahead', words: 'still to come' } : { state: 'none', words: 'no workout' }
}

/** Four weeks, a row each, Monday to Sunday. */
function DaySquares({ days, today }: { days: HomeDay[]; today: string }) {
  return (
    <div className="w-fit flex-none" data-day-squares="">
      <div aria-hidden="true" className={`grid grid-cols-7 gap-1 text-center ${SMALL}`}>
        {['M', 'T', 'W', 'T', 'F', 'S', 'S'].map((letter, i) => <span key={i}>{letter}</span>)}
      </div>
      <ol className="mt-1 grid grid-cols-7 gap-1">
        {days.map((day) => {
          const { state, words } = stateOf(day, today)
          const said = `${formatDay(day.day)}: ${words}`
          return (
            <li key={day.day} title={said} data-day={day.day} data-day-state={state} aria-current={day.day === today ? 'date' : undefined}
              className={`flex size-9 items-center justify-center rounded-md text-xs/5 tabular-nums ${SQUARE[state]} ${day.day === today ? 'outline-2 outline-offset-1 outline-blue-500' : ''}`}>
              <span aria-hidden="true">{dayOfMonth(day.day)}</span>
              <span className="sr-only">{said}</span>
            </li>
          )
        })}
      </ol>
    </div>
  )
}

export function Streak({ home }: { home: HomeAnswer }) {
  const light = home.days.some((day) => stateOf(day, home.today).state === 'some')
  return (
    <section aria-labelledby="streak-heading" data-home="streak" data-streak-weeks={home.streak_weeks.length}>
      <Subheading id="streak-heading">Streak and activity</Subheading>
      <div className="mt-1 flex flex-col gap-x-10 gap-y-3 sm:mt-3 sm:flex-row-reverse sm:items-center sm:justify-end">
        <div className="max-w-md space-y-2">
          <Text>{streakText(home)}</Text>
          <Text>
            The last 4 weeks. Filled: at least 10 minutes of moving time that day.
            {light && ' Grey: a shorter workout, or one still being worked out.'}{' '}
            <TextLink href="/calendar">Calendar</TextLink>
          </Text>
        </div>
        <DaySquares days={home.days} today={home.today} />
      </div>
    </section>
  )
}

/** What needs him, a line each, straight under the day. The last line is a place kept free: the gap above "This week"
 * is as tall as a line and its space, whether a line is in it or not. So a note that comes after the page (`late`)
 * lands in the gap and moves nothing, and without notes there is only the page's usual space. A line never wraps. */
export function HomeNotes({ notes, late }: { notes: HomeNote[]; late: HomeNote | null }) {
  const lines = notes.map((note) => <NoteLine key={note.key} note={note} />)
  const last = late === null ? null : <NoteLine note={late} />
  return (
    <div className="mt-3" data-notes-place="">
      {lines.length > 0 || last !== null ? (
        <section aria-label={NEEDS_A_LOOK} data-home="notes">
          {lines}
          <div className="h-12">{last}</div>
        </section>
      ) : <div className="h-12" />}
    </div>
  )
}

function NoteLine({ note }: { note: HomeNote }) {
  return (
    <p data-note={note.key} className="flex h-8 items-center gap-x-2 text-sm/6">
      <Badge color="amber" className="flex-none">{NEEDS_A_LOOK}</Badge>
      <TextLink href={note.href} className="truncate">{note.text}</TextLink>
    </p>
  )
}
