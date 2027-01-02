// One workout's page, `/workouts/<id>` (step 7b): its name, sport, day and local time; its cleaned numbers; its
// records as they stood when it was done; its route on a map; its charts; the edit form (WorkoutEdit.tsx); and,
// apart and named as such, what its file said. A workout still being worked out has no numbers and no charts
// (pending); one whose rows are out of date says so. The map loads only for a workout with a line (MapLibre's own
// chunk), the charts only with their numbers (ECharts' own chunk); while the line is pending (a recompute waits or
// runs) the page asks for it again by itself (api/workout.ts), so the map appears when the worker has made it; a
// line that is missing (nothing will make it before the next update) is said so, and not asked for again. The
// second under a chart's pointer is marked on the map (`hover`). A workout without a file (entered by hand: a row
// of Strava's list) is marked so: its numbers are its list's, it has no map, no charts and no records, and in place
// of "as recorded" its page says what the list gave ("as entered").
//
// Swim records fix, part 2: under its records, a switch "Leave out of records" (any workout from a file, any
// sport); while it is on, the page says the workout is left out. "It's fine" (set on the records page's check)
// shows here too, with "Take back".
//
// Above it the switch "Not training" (any workout): it then counts for nothing, its load reads "not counted", and
// "Leave out of records" goes away, being part of it.
import { MapIcon } from '@heroicons/react/20/solid'
import { Suspense, useRef, useState } from 'react'
import { useParams } from 'react-router'
import { ApiError } from '../api/client'
import { useFreshnessAnswer } from '../api/freshness'
import { heatmapHref } from '../api/heatmap'
import { useSetNotTraining, useSetRecordsChoice, useWorkout, useWorkoutRoute, workoutId, type WorkoutDetail, type WorkoutRoute } from '../api/workout'
import { EmptyState } from '../blocks/empty-state'
import { Fold, HowItWorks } from '../blocks/fold'
import { Stats, type Stat } from '../blocks/stats'
import { Badge } from '../catalyst/badge'
import { Button } from '../catalyst/button'
import { Description, Label } from '../catalyst/fieldset'
import { Heading, Subheading } from '../catalyst/heading'
import { Switch, SwitchField } from '../catalyst/switch'
import { Text, TextLink } from '../catalyst/text'
import { newSquaresText } from '../explored'
import { NONE, duration, formatDay, km, metres, points, speed, wallClock } from '../format/units'
import { BackLink } from '../layout/BackLink'
import { useTitle } from '../layout/titles'
import { lazyPage } from '../lazyPage'
import { ROUTE_BOX } from '../map/box'
import { badgeText, clocksValue } from '../records'
import { ENTERED_BY_HAND, NOT_TRAINING, SPORTS, cadenceText, rateLabel, rateText, workoutName } from '../sport'
import { saveProblemText } from './editFields'
import { Problem, RefreshProblem, SaveProblem } from './Problem'
import { WorkoutEdit } from './WorkoutEdit'

const RouteMap = lazyPage(() => import('../map/RouteMap'))
const WorkoutCharts = lazyPage(() => import('../chart/WorkoutCharts'))

const METHODS: Record<string, string> = {
  power: 'your power',
  grade_adjusted_pace: 'your pace, with the hills counted',
  swim_pace: 'your swim pace',
  heart_rate: 'your heart rate',
  rpe: 'your rating',
  fallback: 'the time alone',
}
// How sure the load is. High says nothing: that is the usual case.
const HOW_SURE: Record<string, string> = { medium: '; a fair estimate here', low: '; a rough guess here' }

/** Where the load comes from, in a line under the numbers. */
function loadText(method: string, confidence: string | null): string {
  return `Load worked out from ${METHODS[method] ?? method}${HOW_SURE[confidence ?? ''] ?? ''}.`
}

function NoSuchWorkout() {
  return (
    <>
      <BackLink fallback="/workouts" />
      <Heading className="mt-4">No such workout</Heading>
      <Text className="mt-2" data-workout-missing>
        There is no workout with this address. It may have been removed, or the link is wrong.
      </Text>
    </>
  )
}

/** The cleaned numbers, as stats: the ones the workout has (an indoor ride has no distance, a strength session no
 * pace), with the averages of heart rate and power where there are. */
function numbers(found: WorkoutDetail): Stat[] {
  const w = found.workout
  const stats: Stat[] = []
  if (w.distance_m !== null && w.distance_m > 0) stats.push({ key: 'distance', name: 'Distance', value: km(w.distance_m) })
  stats.push({ key: 'moving', name: 'Moving time', value: duration(w.moving_s) })
  const rate = rateLabel(w.sport)
  if (rate && w.avg_speed_mps !== null) stats.push({ key: 'rate', name: rate, value: rateText(w.sport, w.avg_speed_mps) })
  if (w.climb_m !== null) stats.push({ key: 'climb', name: 'Climb', value: metres(w.climb_m) })
  stats.push({ key: 'load', name: 'Load', value: w.not_training ? 'not counted' : points(w.load_points) })
  if (found.avg_heart_rate !== null) {
    stats.push({ key: 'heart-rate', name: 'Average heart rate', value: `${Math.round(found.avg_heart_rate)} bpm` })
  }
  if (found.avg_power !== null) stats.push({ key: 'power', name: 'Average power', value: `${Math.round(found.avg_power)} W` })
  return stats
}

/** Why the numbers are missing or may change: pending (a row isn't there yet), or out of date (another version
 * of the maths, or worked out for the sport it had before: being worked out again while the worker runs). */
function RowsNotice({ found, updating }: { found: WorkoutDetail; updating: boolean }) {
  const { pending } = found.workout
  let text: string | null = null
  let state = ''
  if (found.outdated) {
    state = 'outdated'
    text = pending
      ? `This workout is ${updating ? 'being worked out again' : 'to be worked out again at the next update'}: its numbers come when that is done.`
      : `These numbers come from an older version of the app's maths: ${updating ? 'they are being worked out again' : 'the next update works them out again'}.`
  } else if (pending) {
    state = 'pending'
    text = 'The numbers come once the workout is worked out.'
  }
  if (text === null) return null
  return (
    <p data-workout-state={state} className="mt-6 rounded-lg bg-zinc-50 px-4 py-3 text-sm/6 text-zinc-700 ring-1 ring-zinc-950/5 dark:bg-white/5 dark:text-zinc-300 dark:ring-white/10">
      {text}
    </p>
  )
}

const CHOICE_NOTE = 'mt-3 rounded-lg bg-zinc-50 px-4 py-3 text-sm/6 text-zinc-700 ring-1 ring-zinc-950/5 dark:bg-white/5 dark:text-zinc-300 dark:ring-white/10'

function Records({ found }: { found: WorkoutDetail }) {
  if (!found.workout.has_file) return null // entered by hand: never in the records
  if (found.records.length === 0 && !found.records_pending) return null
  return (
    <section className="mt-10" aria-labelledby="records-heading">
      <Subheading id="records-heading">Records</Subheading>
      {found.records_pending && <Text className="mt-1" data-records-pending>The records are being worked out: these may change.</Text>}
      {found.records.length > 0 && <Text className="mt-1">As they stood when you did it.</Text>}
      {found.records.length > 0 && (
        <ul className="mt-3 flex flex-wrap gap-2" data-records>
          {found.records.map((badge) => (
            <li key={`${badge.effort} ${badge.year}`} data-record={badge.effort}>
              <Badge color={badge.rank_at_time === 1 ? 'amber' : 'zinc'}>
                {badgeText(badge)}
                <span className="font-normal text-zinc-500 dark:text-zinc-400">{clocksValue(badge)}</span>
              </Badge>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

/** The switch "Not training". It shows what was pressed while it is saved (and is not disabled then: the keyboard's
 * place stays on it), and the state after it, said to a screen reader too. */
function NotTrainingSection({ found }: { found: WorkoutDetail }) {
  const save = useSetNotTraining(found.workout.id)
  const stored = found.workout.not_training
  return (
    <section className="mt-10 max-w-xl" aria-label="Does it count" data-not-training={String(stored)}>
      <SwitchField>
        <Label>{NOT_TRAINING}</Label>
        <Description>
          For a boat trip, a drive or a watch left running: it then counts for no load, fitness, record, streak,
          total or explored square. It stays in your lists and among the heatmap&apos;s lines.
        </Description>
        <Switch checked={save.isPending ? save.variables : stored} aria-busy={save.isPending} data-not-training-switch=""
          onChange={(on: boolean) => { if (!save.isPending) save.mutate(on) }} />
      </SwitchField>
      <div role="status" data-not-training-note="">
        {!save.isPending && (stored || save.isSuccess) && (
          <p className={CHOICE_NOTE}>
            {stored ? 'This workout counts for nothing, and is in no record. Nothing of it is deleted.' : 'This workout counts again.'}
          </p>
        )}
      </div>
      {save.isError && <div className="mt-3"><SaveProblem error={save.error} what={saveProblemText(save.error)} shows="this workout shows" /></div>}
    </section>
  )
}

/** His word on the workout's records: the switch "Leave out of records", and "It's fine" with "Take back". A
 * workout entered by hand has no records: no switch. Nor has one that is no training: his word is kept. */
function RecordsChoiceSection({ found }: { found: WorkoutDetail }) {
  const choose = useSetRecordsChoice()
  const section = useRef<HTMLElement>(null)
  if (!found.workout.has_file || found.workout.not_training) return null
  const id = found.workout.id
  const choice = found.records_choice
  // Busy: said (`aria-disabled`), not `disabled`, which would take the focus away from under the keyboard; a second
  // press does nothing.
  const set = (to: typeof choice, then?: () => void) => {
    if (!choose.isPending) choose.mutate({ id, choice: to }, { onSuccess: then })
  }
  // "Take back" goes away with its note: the focus moves to the switch above it, not to nowhere.
  const toSwitch = () => section.current?.querySelector<HTMLElement>('[role="switch"]')?.focus()
  return (
    <section ref={section} className="mt-10 max-w-xl" aria-label="In the records" data-records-choice={choice}>
      <SwitchField>
        <Label>Leave out of records</Label>
        <Description>
          For a wrong recording. Its totals, streaks, load and fitness stay.
        </Description>
        <Switch checked={choice === 'left_out'} aria-disabled={choose.isPending} data-left-out-switch=""
          onChange={(on: boolean) => set(on ? 'left_out' : 'none')} />
      </SwitchField>
      {choice === 'left_out' && (
        <p className={CHOICE_NOTE} data-left-out-note="">This workout is left out of the records.</p>
      )}
      {choice === 'fine' && (
        <div className={`${CHOICE_NOTE} flex flex-wrap items-center justify-between gap-x-4 gap-y-2`} data-fine-note="">
          <span>You checked its records: they&apos;re fine. It stays off the list to check.</span>
          <Button plain aria-disabled={choose.isPending} data-take-back="" onClick={() => set('none', toSwitch)}>
            Take back
          </Button>
        </div>
      )}
      {choose.isError && <div className="mt-3"><SaveProblem error={choose.error} what={saveProblemText(choose.error)} shows="this workout shows" /></div>}
    </section>
  )
}

function MapSection({ route, found, hover }: { route: WorkoutRoute | undefined; found: WorkoutDetail; hover: number | null }) {
  const squares = newSquaresText(found.new_squares)
  if (route === undefined || route.state === 'none') return null // no map at all without a line
  if (route.state === 'pending') {
    return (
      <EmptyState icon={MapIcon} title="The map comes soon" className="mt-10" data-route="pending">
        The route is being worked out with the workout&apos;s other numbers; this page shows it when it is there.
      </EmptyState>
    )
  }
  if (route.state === 'missing') {
    return (
      <EmptyState icon={MapIcon} title="The map is made at the next update" className="mt-10" data-route="missing">
        This workout&apos;s route hasn&apos;t been worked out, and nothing is working on it now: the app&apos;s next
        update works it out. The rest of the page is as it should be.
      </EmptyState>
    )
  }
  return (
    <section className="mt-10" aria-labelledby="map-heading" data-route="route">
      <Subheading id="map-heading">Route</Subheading>
      <Text className="mt-1">
        {route.indoor ? 'Indoors: the route the app recorded in its own world. ' : ''}
        {route.segments.some((segment) => segment.kind === 'cut')
          ? 'The grey dashes are a stretch cut out of the training time (a car or a lift).'
          : ''}
        {route.outdated ? ' Made by an older version of the app: the next update makes it again.' : ''}
      </Text>
      {squares !== null && (
        <Text className="mt-1" data-new-squares={found.new_squares ?? ''}>
          {squares} on your{' '}
          <TextLink href={heatmapHref({ year: Number(found.workout.day.slice(0, 4)), sport: null, show: 'explored' })}>explored map</TextLink>.
        </Text>
      )}
      <div className="mt-3">
        <Suspense fallback={<div className={`${ROUTE_BOX} bg-zinc-50 dark:bg-white/5`} data-map="loading" />}>
          <RouteMap route={route} hover={hover} />
        </Suspense>
      </div>
    </section>
  )
}

/** What the list said of a workout entered by hand (no file): its type, times, distance, climb and rating, each as
 * it read (a value that didn't is not there). */
function AsEntered({ found }: { found: WorkoutDetail }) {
  const r = found.as_recorded
  const rows: [string, string][] = [
    ['Type in the list', r.sport ?? NONE],
    ['Elapsed time', duration(r.elapsed_s)],
    ['Moving time', duration(r.timer_s)],
    ['Distance', r.distance_m === null ? NONE : km(r.distance_m)],
    ['Climb', metres(r.ascent_m)],
    ['Rating (RPE)', r.perceived_exertion === null ? NONE : String(r.perceived_exertion)],
  ]
  return (
    <section className="mt-12 rounded-lg bg-zinc-50 px-4 py-4 sm:px-6 dark:bg-white/5" aria-labelledby="entered-heading" data-as-entered>
      <h2 id="entered-heading" className="text-sm/6 font-semibold text-zinc-950 dark:text-white">As entered</h2>
      <p className="text-xs/5 text-zinc-500 dark:text-zinc-400">
        This workout was entered by hand, without a file: the numbers above are what its list gave, and it has no
        map, no charts and no records. Its load comes from a rating (yours, else the list&apos;s), else from its time.
      </p>
      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-4">
        {rows.filter(([, value]) => value !== NONE).map(([name, value]) => (
          <div key={name} className="min-w-0">
            <dt className="truncate text-xs/5 text-zinc-500 dark:text-zinc-400">{name}</dt>
            <dd className="truncate text-sm/6 text-zinc-700 tabular-nums dark:text-zinc-300">{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  )
}

function AsRecorded({ found }: { found: WorkoutDetail }) {
  const r = found.as_recorded
  const sport = [r.sport, r.sub_sport].filter((part) => part !== null && part !== 'generic').join(', ')
  const rows: [string, string][] = [
    ['Sport in the file', sport || NONE],
    ['Elapsed time', duration(r.elapsed_s)],
    ['Timer time', duration(r.timer_s)],
    ['Distance', r.distance_m === null ? NONE : `${km(r.distance_m)}${r.distance_source === 'device' ? ', the device\'s' : r.distance_source === 'gps' ? ', from GPS' : r.distance_source === 'lengths' ? ', from lengths' : ''}`],
    ['Ascent', metres(r.ascent_m)],
    ['Descent', metres(r.descent_m)],
    ['Average speed', speed(r.avg_speed_mps)],
    ['Average heart rate', r.avg_heart_rate === null ? NONE : `${Math.round(r.avg_heart_rate)} bpm`],
    ['Highest heart rate', r.max_heart_rate === null ? NONE : `${Math.round(r.max_heart_rate)} bpm`],
    ['Average power', r.avg_power === null ? NONE : `${Math.round(r.avg_power)} W`],
    ['Highest power', r.max_power === null ? NONE : `${Math.round(r.max_power)} W`],
    ['Average cadence', r.avg_cadence === null ? NONE : cadenceText(found.workout.sport, r.avg_cadence)],
  ]
  // Folded shut, small, and named as what it is: the file's own summary is never one of the page's numbers.
  return (
    <Fold title="As recorded" className="mt-12 rounded-lg bg-zinc-50 px-4 py-4 sm:px-6 dark:bg-white/5" data-as-recorded="">
      <p className="mt-1 text-xs/5 text-zinc-500 dark:text-zinc-400">
        What the file itself said, before cleaning (a car drive or a pause the watch missed is in it): not the
        numbers above.
      </p>
      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-4">
        {rows.filter(([, value]) => value !== NONE).map(([name, value]) => (
          <div key={name} className="min-w-0">
            <dt className="truncate text-xs/5 text-zinc-500 dark:text-zinc-400">{name}</dt>
            <dd className="truncate text-sm/6 text-zinc-700 tabular-nums dark:text-zinc-300">{value}</dd>
          </div>
        ))}
      </dl>
    </Fold>
  )
}

export default function Workout() {
  const params = useParams()
  const id = workoutId(params.id)
  const detail = useWorkout(id)
  const route = useWorkoutRoute(detail.data === undefined ? null : id)
  // The frame's freshness answer, read here (not useFreshness: the frame's own notice asks the pages for
  // their data again when it clears, once), with no poll of its own (review of 7c, C1).
  const freshness = useFreshnessAnswer()
  const [hover, setHover] = useState<number | null>(null)
  useTitle(detail.data === undefined ? null : workoutName(detail.data.workout))
  if (id === null) return <NoSuchWorkout />
  if (detail.isPending) return <><BackLink fallback="/workouts" /><Text className="mt-8">Loading…</Text></>
  // The workout is gone (the server's clear answer), also when the page showed it before.
  if (detail.error instanceof ApiError && detail.error.status === 404) return <NoSuchWorkout />
  // Only without an answer: a refresh that fails never takes the page away, nor an open edit form (C4).
  if (detail.data === undefined) {
    return <><BackLink fallback="/workouts" /><div className="mt-8"><Problem error={detail.error} retry={() => void detail.refetch()} /></div></>
  }
  const found = detail.data
  const w = found.workout
  const sport = SPORTS[w.sport]
  const name = workoutName(w)
  return (
    <article data-workout-page={w.id} data-route-state={route.data?.state ?? (route.isError ? 'error' : 'loading')}>
      <RefreshProblem query={detail} />
      <BackLink fallback="/workouts" />
      <div className="mt-4 flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
        <Heading className="min-w-0 break-words" data-workout-name>{name}</Heading>
        <WorkoutEdit found={found} />
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm/6 text-zinc-500 dark:text-zinc-400">
        {/* Without a name of his own the heading says the sport already. */}
        {w.name.trim() !== '' && <Badge color={sport.badge}>{sport.label}</Badge>}
        {w.indoor && <Badge color="zinc">Indoors</Badge>}
        {!w.has_file && <Badge color="zinc" data-by-hand="">{ENTERED_BY_HAND}</Badge>}
        {w.not_training && <Badge color="zinc" data-not-training-badge="">{NOT_TRAINING}</Badge>}
        <time dateTime={w.local_start}>
          {formatDay(w.day)}, {wallClock(w.local_start)}
        </time>
        {w.pending && <Badge color="amber">Pending</Badge>}
      </div>
      <RowsNotice found={found} updating={freshness.data?.pending === true} />
      {!w.pending && (
        <>
          <Stats className="mt-8" stats={numbers(found)} data-workout-numbers="" />
          {found.load_method !== null && (
            <Text className="mt-2" data-load-method>
              {loadText(found.load_method, found.load_confidence)}
            </Text>
          )}
        </>
      )}
      <Records found={found} />
      <NotTrainingSection key={w.id} found={found} />
      <RecordsChoiceSection found={found} />
      <MapSection route={route.data} found={detail.data} hover={hover} />
      {!w.pending && w.has_file && (
        <section className="mt-10" aria-labelledby="charts-heading">
          <Subheading id="charts-heading">Charts</Subheading>
          <Text className="mt-1">Zoom with the slider, the wheel or a pinch.</Text>
          <HowItWorks className="mt-1">
            <p>The line is the average of each stretch; the pale band goes from its lowest to its highest value.</p>
            <p>Mistakes in the recording are cleaned first: a car drive, a jump of the GPS, a pause the watch missed.</p>
            {route.data?.state === 'route' && <p>Point at a chart, and the map shows where that was.</p>}
          </HowItWorks>
          <div className="mt-3">
            <Suspense fallback={<div className="h-72 w-full rounded-lg bg-zinc-50 dark:bg-white/5" data-chart="loading" />}>
              <WorkoutCharts id={w.id} sport={w.sport} avgCadence={found.as_recorded.avg_cadence} onHover={setHover} />
            </Suspense>
          </div>
        </section>
      )}
      {/* Only a route never had: a poll that failed keeps the answer shown, and the next one asks again. */}
      {route.isError && route.data === undefined && (
        <div className="mt-10"><Problem error={route.error} retry={() => void route.refetch()} /></div>
      )}
      {w.has_file ? <AsRecorded found={found} /> : <AsEntered found={found} />}
    </article>
  )
}
