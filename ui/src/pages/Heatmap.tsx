// The heatmap, `/heatmap` (step 7c, phase C): where the outdoor workouts of one year went, their light lines drawn
// see-through on a map (map/HeatmapMap.tsx, MapLibre's chunk), one sport or all. The address says the year and the
// sport (`/heatmap?year=2026&sport=run`) and nothing else: never a place, never a view of the map. Without a year,
// the last workout's. The map starts where most of the lines are, and says how many are far from there (a trip:
// a zoom out away); when no place holds most of them, it starts with all of them and says so. Only outdoor
// workouts' training lines are drawn: never a car drive or a lift cut out of a workout, never an indoor workout.
// The page says when some lines of the year are still being worked out (pending: it asks again by itself every
// half minute), when some won't be before the next update (missing), and when some come from older maths.
import { MapIcon } from '@heroicons/react/20/solid'
import { Suspense } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import { heatmapHref, useHeatmap, viewOf, yearsOf, type Heatmap as HeatmapAnswer } from '../api/heatmap'
import { useMe } from '../api/me'
import { EmptyState } from '../blocks/empty-state'
import { Field, Label } from '../catalyst/fieldset'
import { Heading } from '../catalyst/heading'
import { Select } from '../catalyst/select'
import { Text } from '../catalyst/text'
import { lazyPage } from '../lazyPage'
import { firstView, sportsOf } from '../map/heatmap'
import { SPORTS, type Sport } from '../sport'
import { Problem } from './Problem'

const HeatmapMap = lazyPage(() => import('../map/HeatmapMap'))
const ORDER = Object.keys(SPORTS) as Sport[]

function Notices({ data }: { data: HeatmapAnswer }) {
  const box = 'mt-4 rounded-lg bg-zinc-50 px-4 py-3 text-sm/6 text-zinc-700 ring-1 ring-zinc-950/5 dark:bg-white/5 dark:text-zinc-300 dark:ring-white/10'
  return (
    <>
      {data.pending && (
        <p className={box} data-heatmap-state="pending">
          Some workouts&apos; lines are being worked out: the map adds them by itself when they are there.
        </p>
      )}
      {data.missing && (
        <p className={box} data-heatmap-state="missing">
          Some workouts&apos; lines aren&apos;t worked out, and nothing is working on them now: the app&apos;s next
          update makes them. The map shows the others.
        </p>
      )}
      {data.outdated && (
        <p className={box} data-heatmap-state="outdated">
          Some lines come from an older version of the app&apos;s maths: they are drawn as they are, and the next
          update makes them again.
        </p>
      )}
      {data.capped && (
        <p className={box} data-heatmap-state="capped">
          This year holds more lines than one map shows: its earliest workouts are left out.
        </p>
      )}
    </>
  )
}

export default function Heatmap() {
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const view = viewOf(params)
  const me = useMe()
  const last = me.data?.last_workout_day ?? null
  const year = view.year ?? (last === null ? null : Number(last.slice(0, 4)))
  const heatmap = useHeatmap(year)
  if (me.isError) return <><Heading>Heatmap</Heading><div className="mt-8"><Problem error={me.error} retry={() => void me.refetch()} /></div></>
  if (me.data?.first_workout_day === null) {
    return (
      <>
        <Heading>Heatmap</Heading>
        <EmptyState icon={MapIcon} title="No workouts yet" className="mt-10" data-empty="heatmap">
          The heatmap draws where the outdoor workouts went: once there are some, they show here.
        </EmptyState>
      </>
    )
  }
  const years = [...new Set([...yearsOf(me.data?.first_workout_day ?? null, last), ...(year === null ? [] : [year])])]
    .sort((a, b) => b - a)
  const data = heatmap.data
  const sports = [...new Set([...(data === undefined ? [] : sportsOf(data.lines, ORDER)), ...(view.sport === null ? [] : [view.sport])])]
  const shown = data === undefined ? 0 : data.lines.filter((line) => view.sport === null || line.sport === view.sport).length
  // What the map's first view shows (map/heatmap.ts): where most of the lines are, with how many are far from
  // there, or every line when no place holds most of them; the words say which.
  const first = data === undefined ? null : firstView(data.lines, view.sport)
  const away = first?.away ?? 0
  return (
    <div data-heatmap-page={`${year ?? ''}:${view.sport ?? 'all'}`}>
      <Heading>Heatmap</Heading>
      <Text className="mt-2 max-w-3xl">
        Where the year&apos;s outdoor workouts went, each drawn see-through: where you go often shows darker. Only the
        training time is drawn, never a stretch by car or lift, and never an indoor workout. Click or tap a line to
        open its workout.
      </Text>
      <div className="mt-6 flex flex-wrap items-end gap-x-6 gap-y-4">
        <Field className="w-full sm:w-48">
          <Label>Year</Label>
          <Select name="year" value={year === null ? '' : String(year)}
            onChange={(event) => void navigate(heatmapHref({ year: Number(event.target.value), sport: view.sport }))}>
            {years.map((option) => <option key={option} value={String(option)}>{option}</option>)}
          </Select>
        </Field>
        <Field className="w-full sm:w-64">
          <Label>Sport</Label>
          <Select name="sport" value={view.sport ?? ''}
            onChange={(event) => void navigate(heatmapHref({ year: view.year, sport: (event.target.value || null) as Sport | null }))}>
            <option value="">All sports</option>
            {sports.map((sport) => <option key={sport} value={sport}>{SPORTS[sport].label}</option>)}
          </Select>
        </Field>
      </div>
      {heatmap.isError && heatmap.data === undefined && (
        <div className="mt-8"><Problem error={heatmap.error} retry={() => void heatmap.refetch()} /></div>
      )}
      {data !== undefined && (
        <>
          <Notices data={data} />
          <Text className="mt-4" data-heatmap-count={shown} data-heatmap-away={away}
            data-heatmap-view={first === null || first.bounds === null ? '' : first.most ? 'most' : 'all'}>
            {shown === 0
              ? `No outdoor workout with a line in ${data.year}${view.sport === null ? '' : ` for ${SPORTS[view.sport].label.toLowerCase()}`}.`
              : `${shown} ${shown === 1 ? 'workout' : 'workouts'} in ${data.year}.`}
            {first?.most === true && away > 0 && ` The map starts where most of them are: ${away} ${away === 1 ? 'is' : 'are'} far from there, zoom out to see ${away === 1 ? 'it' : 'them'}.`}
            {first?.most === false && shown > 1 && ' They are in places far apart: the map starts with all of them.'}
          </Text>
          <div className="mt-3">
            <Suspense fallback={<div className="h-[28rem] w-full rounded-lg bg-zinc-50 sm:h-[36rem] dark:bg-white/5" data-map="loading" />}>
              <HeatmapMap data={data} sport={view.sport} onOpen={(id) => void navigate(`/workouts/${id}`)} />
            </Suspense>
          </div>
        </>
      )}
      {data === undefined && heatmap.isPending && heatmap.fetchStatus !== 'idle' && <Text className="mt-8">Loading…</Text>}
    </div>
  )
}
