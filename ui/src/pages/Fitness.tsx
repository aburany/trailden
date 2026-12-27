// The form chart, `/fitness` (step 7c): fitness and fatigue, and form with its usual level, for the classic
// number (every sport together) or one sport at a time (the picker), over three months, a year or everything
// (the address says which: `/fitness?sport=run&range=3m`). The days before the numbers have settled (the first 126
// days of the history) are drawn faint and dashed and said to be still building up: not hidden, not numbers to
// trust. A click or a tap on a day explains it below (FitnessDayPanel): which workouts moved its fitness and its
// fatigue, and by how much. The page says when the numbers are being worked out (pending) and when they come
// from an older version of the app's maths (outdated). Form is shown as it is stored, next to its usual level:
// no zone, no band, no word of risk (Ákos, 7c). The chart is ECharts' chunk (chart/FitnessChart.tsx).
import { ChartBarIcon } from '@heroicons/react/20/solid'
import { Suspense, useMemo, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import {
  ALL, RANGES, fitnessHref, rangeKey, rangeOf, scopeOf, sportOf, useFitnessChart, type FitnessChart, type FitnessScope,
} from '../api/fitness'
import { useFreshnessAnswer } from '../api/freshness'
import { useMe } from '../api/me'
import { ButtonGroup } from '../blocks/button-group'
import { EmptyState } from '../blocks/empty-state'
import { HowItWorks } from '../blocks/fold'
import { Button } from '../catalyst/button'
import { Field, Label } from '../catalyst/fieldset'
import { Heading } from '../catalyst/heading'
import { Select } from '../catalyst/select'
import { Text, TextLink } from '../catalyst/text'
import { COLOURS } from '../chart/colours'
import { buildingUp, formAxis, modelSettledFrom, stepDay } from '../chart/fitnessSeries'
import { formatDay, type Day } from '../format/units'
import { lazyPage } from '../lazyPage'
import { SPORTS } from '../sport'
import { FitnessDayPanel } from './FitnessDayPanel'
import { Problem } from './Problem'

const FitnessChartView = lazyPage(() => import('../chart/FitnessChart'))

function scopeLabel(scope: FitnessScope): string {
  const sport = sportOf(scope)
  return sport === null ? 'All sports (the classic number)' : SPORTS[sport].label
}

/** Why the numbers may change, or come from older maths: said on the page (the frame's notice says "updating"
 * too, but not what it means here). */
function StateNotice({ data, updating }: { data: FitnessChart; updating: boolean }) {
  let text: string | null = null
  let state = ''
  if (data.outdated) {
    state = 'outdated'
    text = `These numbers come from an older version of the app's maths: ${updating ? 'they are being worked out again' : 'the next update works them out again'}. Until then no usual level of form is shown.`
  } else if (data.pending) {
    state = 'pending'
    text = 'New workouts are being worked out: these numbers may still change.'
  }
  if (text === null) return null
  return (
    <p data-fitness-state={state} className="mt-6 rounded-lg bg-zinc-50 px-4 py-3 text-sm/6 text-zinc-700 ring-1 ring-zinc-950/5 dark:bg-white/5 dark:text-zinc-300 dark:ring-white/10">
      {text}
    </p>
  )
}

function Legend({ sport }: { sport: boolean }) {
  const item = (colour: string, dashed: boolean, text: string, key: string) => (
    <li key={key} className="flex items-center gap-x-2" data-legend={key}>
      <svg aria-hidden="true" viewBox="0 0 24 6" className="h-1.5 w-6 flex-none">
        <line x1="0" y1="3" x2="24" y2="3" stroke={colour} strokeWidth="2.5" strokeDasharray={dashed ? '5 3' : undefined} />
      </svg>
      {text}
    </li>
  )
  return (
    <ul className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-sm/6 text-zinc-600 dark:text-zinc-400">
      {item(COLOURS.fitness, false, 'Fitness', 'fitness')}
      {item(COLOURS.fatigue, false, 'Fatigue', 'fatigue')}
      {item(COLOURS.form, false, 'Form', 'form')}
      {sport ? item(COLOURS.usual, true, 'Usual level of form', 'usual') : item(COLOURS.zero, true, 'Usual level of form: 0', 'zero')}
      {item(COLOURS.building, true, 'Faint and dashed: still building up', 'building')}
    </ul>
  )
}

export default function Fitness() {
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const scope = scopeOf(params.get('sport'))
  const range = rangeKey(params.get('range'))
  const me = useMe()
  const days = me.data === undefined ? null : rangeOf(range, me.data.today, me.data.first_workout_day, me.data.last_workout_day)
  const chart = useFitnessChart(scope, me.data?.first_workout_day === null ? null : days)
  const freshness = useFreshnessAnswer()
  const [chosen, setChosen] = useState<Day | null>(null)
  // The form axis runs over the settled values (review of 7c, S3): the start-up beyond it is cut off, and said.
  // Worked out once an answer (the chart redraws when it changes).
  const answer = chart.data
  const axis = useMemo(() => (answer === undefined ? null
    : formAxis(answer.days, answer.form, answer.usual, modelSettledFrom(answer.settled_from), answer.form_unit === 'points')),
  [answer])

  if (me.isError && me.data === undefined) return <><Heading>Fitness</Heading><div className="mt-8"><Problem error={me.error} retry={() => void me.refetch()} /></div></>
  const data = chart.data
  // The picker: the classic number, and the sports the athlete has numbers of (the server's list); the one the
  // address asks for stays there while its answer comes.
  const scopes: FitnessScope[] = [...new Set<FitnessScope>([ALL, ...(data?.scopes ?? []), scope])]
  const building = data === undefined ? null : buildingUp(data.days, modelSettledFrom(data.settled_from))
  const showing = data !== undefined && data.scope === scope
  // A day chosen in another range is let go when the days shown no longer hold it.
  const day = chosen !== null && data !== undefined && data.days.includes(chosen) ? chosen : null
  const step = (by: -1 | 1) => {
    if (day === null || data === undefined) return
    const next = stepDay(data.days, day, by)
    if (next !== null) setChosen(next)
  }
  return (
    <div data-fitness-page={scope} data-fitness-range={range}>
      <Heading>Fitness</Heading>
      <Text className="mt-2">How fit you are, how tired, and how fresh: from the load of your workouts.</Text>
      <HowItWorks className="mt-1">
        <p>Fitness is the average daily load of about the last six weeks, fatigue of about the last week. Recent days count more.</p>
        <p>Form is how fresh a day starts: the fitness of the day before minus its fatigue.</p>
        <p>With one sport chosen, form is a percentage of that sport&apos;s fitness. Your other sports count for it in part, so it is
          usually not 0: look at it next to its usual level.</p>
        <p>With all sports together, every sport counts in full, and the usual level is 0.</p>
        <p>The load is worked out against <TextLink href="/thresholds" data-to-thresholds="">your thresholds</TextLink>.</p>
        <p>The first 126 days of your history are too short to trust these numbers: they are drawn faint and dashed. Some reach
          beyond the form chart, which is made for the days after them, and are cut off at its edge.</p>
      </HowItWorks>

      <div className="mt-6 flex flex-wrap items-end gap-x-6 gap-y-4">
        <Field className="w-full sm:w-72">
          <Label>Sport</Label>
          <Select
            name="sport"
            value={scope}
            onChange={(event) => {
              setChosen(null)
              void navigate(fitnessHref(event.target.value as FitnessScope, range))
            }}
          >
            {scopes.map((option) => <option key={option} value={option}>{scopeLabel(option)}</option>)}
          </Select>
        </Field>
        <ButtonGroup
          label="The days shown"
          chosen={range}
          choices={RANGES.map((option) => ({ key: option.key, label: option.label, href: fitnessHref(scope, option.key) }))}
          data-ranges=""
        />
      </div>

      {me.data?.first_workout_day === null && (
        <EmptyState icon={ChartBarIcon} title="No workouts yet" className="mt-10" data-empty="fitness">
          Fitness, fatigue and form come from the workouts&apos; load: once there are workouts, they show here.
        </EmptyState>
      )}
      {chart.isError && <div className="mt-8"><Problem error={chart.error} retry={() => void chart.refetch()} /></div>}
      {(me.isPending || (chart.isPending && chart.fetchStatus !== 'idle')) && <Text className="mt-8">Loading…</Text>}

      {data !== undefined && (
        <>
          <StateNotice data={data} updating={freshness.data?.pending === true} />
          {data.days.length === 0 ? (
            <EmptyState icon={ChartBarIcon} title={`No numbers for ${scopeLabel(data.scope).toLowerCase()} in these days`} className="mt-10" data-empty="range">
              Choose a longer range, or another sport.
            </EmptyState>
          ) : (
            <section className="mt-8" aria-label="The chart" data-chart-scope={data.scope} data-showing={showing ? 'asked' : 'previous'}>
              {building !== null && (
                <Text data-building-up={building.until ?? ''} data-form-clipped={axis?.clipped ?? 0}>
                  {building.until === null
                    ? 'All of these numbers are still building up: don\u2019t trust them yet.'
                    : `Before ${formatDay(building.until)} the numbers are still building up: don\u2019t trust them.`}
                </Text>
              )}
              {days?.capped && (
                <Text className="mt-1" data-capped="">The history is longer than one chart holds: the last 20 years are shown.</Text>
              )}
              <div className="mt-3">
                <Suspense fallback={<div className="h-96 w-full rounded-lg bg-zinc-50 dark:bg-white/5" data-chart="loading" />}>
                  <FitnessChartView data={data} chosen={day} onChoose={setChosen} axis={axis} />
                </Suspense>
              </div>
              <Legend sport={data.form_unit === 'percent'} />
              {day === null ? (
                <div className="mt-6 flex flex-wrap items-center gap-x-4 gap-y-2">
                  <Text>Click or tap a day on the chart to see what moved its numbers.</Text>
                  <Button outline onClick={() => setChosen(data.days[data.days.length - 1])} data-explain-last="">
                    Explain {formatDay(data.days[data.days.length - 1])}
                  </Button>
                </div>
              ) : (
                <FitnessDayPanel scope={data.scope} day={day} onStep={step} />
              )}
            </section>
          )}
        </>
      )}
    </div>
  )
}
