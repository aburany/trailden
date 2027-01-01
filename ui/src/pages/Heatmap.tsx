// The heatmap, `/heatmap` (step 7c, phase C): where the outdoor workouts of one year went, or of every year (heatmap
// round 2), one sport or all, on a map (map/HeatmapMap.tsx, MapLibre's chunk) where a place's colour says how many
// workouts pass there (heatmap round 3), with a legend.
// The address says the year (`all` for every year) and the sport (`/heatmap?year=2026&sport=run`) and nothing else:
// never a place, never a view of the map. Without a year, that of the last workout with a line (the default stays one
// year: Ákos decides whether "All years" becomes it). The map starts where most of the lines are, and says how many are far
// from there (a trip: a zoom out away); when no place holds most of them, it starts with all of them and says so.
// Only outdoor workouts' training lines are drawn: never a car drive or a lift cut out of a workout, never an indoor
// workout. The page says when some lines are still being worked out (pending: it asks again by itself every half
// minute), when some won't be before the next update (missing), and when some come from older maths.
import { MapIcon } from '@heroicons/react/20/solid'
import { Suspense } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import { ALL_YEARS, heatmapHref, startYear, useHeatmap, viewOf, yearsOf, type Heatmap as HeatmapAnswer } from '../api/heatmap'
import { useMe } from '../api/me'
import { EmptyState } from '../blocks/empty-state'
import { HowItWorks } from '../blocks/fold'
import { Field, Label } from '../catalyst/fieldset'
import { Heading } from '../catalyst/heading'
import { Select } from '../catalyst/select'
import { Text, TextLink } from '../catalyst/text'
import { linesText } from '../filterText'
import { lazyPage } from '../lazyPage'
import { HEATMAP_BOX, LEGEND_BOX } from '../map/box'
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
          {data.year === null
            ? 'All the years together hold more lines than one map shows: the earliest workouts are left out.'
            : 'This year holds more lines than one map shows: its earliest workouts are left out.'}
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
  const year = view.year ?? startYear(me.data?.last_line_day ?? null, last)
  const heatmap = useHeatmap(year)
  if (me.isError && me.data === undefined) return <><Heading>Heatmap</Heading><div className="mt-8"><Problem error={me.error} retry={() => void me.refetch()} /></div></>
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
  const years = [...new Set([...yearsOf(me.data?.first_workout_day ?? null, last), ...(typeof year === 'number' ? [year] : [])])]
    .sort((a, b) => b - a)
  const data = heatmap.data
  const sports = [...new Set([...(data === undefined ? [] : sportsOf(data.lines, ORDER)), ...(view.sport === null ? [] : [view.sport])])]
  const shown = data === undefined ? 0 : data.lines.filter((line) => view.sport === null || line.sport === view.sport).length
  // What the map's first view shows (map/heatmap.ts): where most of the lines are, with how many are far from
  // there, or every line when no place holds most of them; the words say which.
  const first = data === undefined ? null : firstView(data.lines, view.sport)
  const away = first?.away ?? 0
  const when = data === undefined || data.year === null ? 'all years' : String(data.year)
  return (
    <div className="flex grow flex-col" data-fill-window="" data-heatmap-page={`${year ?? ''}:${view.sport ?? 'all'}`}>
      <Heading>Heatmap</Heading>
      <Text className="mt-2">The darker a line, the more workouts pass there. Click or tap one to open its workout.</Text>
      <HowItWorks className="mt-2">
        <p>Where several workouts pass, a click opens the newest. Zoom in and the lines on screen are drawn in detail.</p>
        <p>Only the training time is drawn, never a stretch by car or lift, and never an indoor workout.</p>
      </HowItWorks>
      <div className="mt-6 flex flex-wrap items-end gap-x-6 gap-y-4">
        <Field className="w-full sm:w-48">
          <Label>Year</Label>
          <Select name="year" value={year === null ? '' : String(year)}
            onChange={(event) => void navigate(heatmapHref({
              year: event.target.value === ALL_YEARS ? ALL_YEARS : Number(event.target.value), sport: view.sport,
            }))}>
            <option value={ALL_YEARS}>All years</option>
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
            {linesText({ shown, all: data.lines.length, sport: view.sport, when })}
            {first?.most === true && away > 0 && ` The map starts where most of them are: ${away} ${away === 1 ? 'is' : 'are'} far from there, zoom out to see ${away === 1 ? 'it' : 'them'}.`}
            {first?.most === false && shown > 1 && ' They are in places far apart: the map starts with all of them.'}
            {view.sport !== null && (
              <> <TextLink href={heatmapHref({ year: view.year, sport: null })} data-all-sports="">Show all sports</TextLink></>
            )}
          </Text>
          <div className="mt-3 flex grow flex-col">
            <Suspense fallback={<><div className={`${HEATMAP_BOX} bg-zinc-50 dark:bg-white/5`} data-map="loading" /><div className={LEGEND_BOX} /></>}>
              <HeatmapMap data={data} sport={view.sport} onOpen={(id) => void navigate(`/workouts/${id}`)} />
            </Suspense>
          </div>
        </>
      )}
      {data === undefined && heatmap.isPending && heatmap.fetchStatus !== 'idle' && <Text className="mt-8">Loading…</Text>}
    </div>
  )
}
