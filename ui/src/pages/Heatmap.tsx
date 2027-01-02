// The heatmap, `/heatmap` (step 7c, phase C): where the outdoor workouts of one year went, or of every year (heatmap
// round 2), one sport or all. Shown one of two ways, by the switch over the map:
// - **the lines** (map/HeatmapMap.tsx, MapLibre's chunk): a place's colour says how many workouts pass there (heatmap
//   round 3), with a legend;
// - **explored** (`show=explored`; map/ExploredMap.tsx): the map's squares he has been in, how many, how many of them
//   were new in the year, and the largest block without a gap. The numbers are the server's (api/explored.ts).
// The address says the year (`all` for every year), the sport and which of the two
// (`/heatmap?year=2026&sport=run&show=explored`) and nothing else: never a place, never a view of the map. Without a
// year, that of the last workout with a line (the default stays one year: Ákos decides whether "All years" becomes
// it). The map starts where most of it is, and says how much is far from there (a trip: a zoom out away); when no
// place holds most of it, it starts with everything and says so.
// Only outdoor workouts' training lines count: never a car drive or a lift cut out of a workout, never an indoor
// workout. The page says when something is still being worked out (pending: it asks again by itself every half
// minute), when some of it won't be before the next update (missing), and when some lines come from older maths.
import { MapIcon } from '@heroicons/react/20/solid'
import { Suspense } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import { useExplored, type Explored as ExploredAnswer } from '../api/explored'
import {
  ALL_YEARS, heatmapHref, startYear, useHeatmap, viewOf, yearsOf, type Heatmap as HeatmapAnswer, type HeatmapShow,
  type HeatmapView,
} from '../api/heatmap'
import { useMe } from '../api/me'
import { ButtonGroup } from '../blocks/button-group'
import { EmptyState } from '../blocks/empty-state'
import { HowItWorks } from '../blocks/fold'
import { Field, Label } from '../catalyst/fieldset'
import { Heading } from '../catalyst/heading'
import { Select } from '../catalyst/select'
import { Text, TextLink } from '../catalyst/text'
import { squaresText } from '../explored'
import { linesText } from '../filterText'
import { lazyPage } from '../lazyPage'
import { HEATMAP_BOX, LEGEND_BOX } from '../map/box'
import { firstView, sportsOf } from '../map/heatmap'
import { firstSquares } from '../map/squares'
import { SPORTS, type Sport } from '../sport'
import { Problem } from './Problem'

const HeatmapMap = lazyPage(() => import('../map/HeatmapMap'))
const ExploredMap = lazyPage(() => import('../map/ExploredMap'))
const SHOWN: { key: HeatmapShow; label: string }[] = [{ key: 'lines', label: 'Lines' }, { key: 'explored', label: 'Explored' }]
const ORDER = Object.keys(SPORTS) as Sport[]

const box = 'mt-4 rounded-lg bg-zinc-50 px-4 py-3 text-sm/6 text-zinc-700 ring-1 ring-zinc-950/5 dark:bg-white/5 dark:text-zinc-300 dark:ring-white/10'

function Notices({ data }: { data: HeatmapAnswer }) {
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

function Lines({ data, view }: { data: HeatmapAnswer; view: HeatmapView }) {
  const navigate = useNavigate()
  const shown = data.lines.filter((line) => view.sport === null || line.sport === view.sport).length
  // What the map's first view shows (map/heatmap.ts): where most of the lines are, with how many are far from
  // there, or every line when no place holds most of them; the words say which.
  const first = firstView(data.lines, view.sport)
  const { away } = first
  const when = data.year === null ? 'all years' : String(data.year)
  return (
    <>
      <Notices data={data} />
      <Text className="mt-4" data-heatmap-count={shown} data-heatmap-away={away}
        data-heatmap-view={first.bounds === null ? '' : first.most ? 'most' : 'all'}>
        {linesText({ shown, all: data.lines.length, sport: view.sport, when })}
        {first.most && away > 0 && ` The map starts where most of them are: ${away} ${away === 1 ? 'is' : 'are'} far from there, zoom out to see ${away === 1 ? 'it' : 'them'}.`}
        {!first.most && shown > 1 && ' They are in places far apart: the map starts with all of them.'}
        <AllSports view={view} />
      </Text>
      <div className="mt-3 flex grow flex-col">
        <Suspense fallback={<><div className={`${HEATMAP_BOX} bg-zinc-50 dark:bg-white/5`} data-map="loading" /><div className={LEGEND_BOX} /></>}>
          <HeatmapMap data={data} sport={view.sport} onOpen={(id) => void navigate(`/workouts/${id}`)} />
        </Suspense>
      </div>
    </>
  )
}

function ExploredNotices({ data }: { data: ExploredAnswer }) {
  return (
    <>
      {data.pending && (
        <p className={box} data-heatmap-state="pending">
          Some workouts&apos; squares are being worked out: the map and its numbers change by themselves until they are
          all there.
        </p>
      )}
      {data.missing && (
        <p className={box} data-heatmap-state="missing">
          Some workouts aren&apos;t counted here: their line is missing or can&apos;t be read. The app&apos;s next update
          makes the missing ones.
        </p>
      )}
      {data.capped && (
        <p className={box} data-heatmap-state="capped">
          That is more squares than one map shows: the ones you haven&apos;t visited for longest are left out of it. The
          numbers count them all.
        </p>
      )}
    </>
  )
}

function Explored({ data, view }: { data: ExploredAnswer; view: HeatmapView }) {
  const first = firstSquares(data.squares)
  const { away } = first
  return (
    <>
      <ExploredNotices data={data} />
      <Text className="mt-4" data-explored={`${data.total}:${data.new ?? ''}:${data.block}`} data-heatmap-away={away}>
        {squaresText(data)}
        {first.most && away > 0 && ` The map starts where you pass most: ${away.toLocaleString('en-GB')} ${away === 1 ? 'square is' : 'squares are'} far from there, zoom out to see ${away === 1 ? 'it' : 'them'}.`}
        {!first.most && data.total > 1 && ' They are in places far apart: the map starts with all of them.'}
        <AllSports view={view} />
      </Text>
      <div className="mt-3 flex grow flex-col">
        <Suspense fallback={<div className={`${HEATMAP_BOX} bg-zinc-50 dark:bg-white/5`} data-map="loading" />}>
          <ExploredMap data={data} />
        </Suspense>
      </div>
    </>
  )
}

/** The way back from one sport, after the numbers. */
function AllSports({ view }: { view: HeatmapView }) {
  if (view.sport === null) return null
  return <> <TextLink href={heatmapHref({ ...view, sport: null })} data-all-sports="">Show all sports</TextLink></>
}

function Explanation({ show }: { show: HeatmapShow }) {
  if (show === 'lines') {
    return (
      <>
        <Text className="mt-2">The darker a line, the more workouts pass there. Click or tap one to open its workout.</Text>
        <HowItWorks className="mt-2">
          <p>Where several workouts pass, a click opens the newest. Zoom in and the lines on screen are drawn in detail.</p>
          <p>Only the training time is drawn, never a stretch by car or lift, and never an indoor workout.</p>
        </HowItWorks>
      </>
    )
  }
  return (
    <>
      <Text className="mt-2">The squares of the map you have been in. Click or tap one to see when.</Text>
      <HowItWorks className="mt-2">
        <p>The map is divided into squares. One counts as soon as a workout&apos;s line touches it, however short the way through.</p>
        <p>The largest block is the biggest area, as many squares high as wide, where you have been in every one: 7&nbsp;x&nbsp;7 is 49 squares without a gap.</p>
        <p>
          A year shows every square you were in that year. New are the ones you had never been in before. With one sport
          chosen, everything is counted from that sport alone: a square you once walked in can be new for your rides.
        </p>
        <p>The squares get smaller further north: 2.4 km wide at the equator, 1.7 km in the Alps, 1.2 km in Oslo.</p>
        <p>Only outdoor training counts: never a stretch by car or lift, an indoor workout, or one marked Not training.</p>
      </HowItWorks>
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
  // Only what is shown is asked for.
  const heatmap = useHeatmap(view.show === 'lines' ? year : null)
  const explored = useExplored(view.show === 'explored' ? year : null, view.sport)
  const shown = view.show === 'lines' ? heatmap : explored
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
  const there = view.show === 'lines'
    ? (heatmap.data === undefined ? [] : sportsOf(heatmap.data.lines, ORDER))
    : ORDER.filter((sport) => explored.data?.sports.includes(sport))
  const sports = [...new Set([...there, ...(view.sport === null ? [] : [view.sport])])]
  return (
    <div className="flex grow flex-col" data-fill-window="" data-heatmap-page={`${year ?? ''}:${view.sport ?? 'all'}`} data-heatmap-show={view.show}>
      <Heading>Heatmap</Heading>
      <Explanation show={view.show} />
      <div className="mt-6 flex flex-wrap items-end gap-x-6 gap-y-4">
        <ButtonGroup label="What the map shows" chosen={view.show}
          choices={SHOWN.map(({ key, label }) => ({ key, label, href: heatmapHref({ ...view, show: key }) }))} />
        <Field className="w-full sm:w-48">
          <Label>Year</Label>
          <Select name="year" value={year === null ? '' : String(year)}
            onChange={(event) => void navigate(heatmapHref({
              ...view, year: event.target.value === ALL_YEARS ? ALL_YEARS : Number(event.target.value),
            }))}>
            <option value={ALL_YEARS}>All years</option>
            {years.map((option) => <option key={option} value={String(option)}>{option}</option>)}
          </Select>
        </Field>
        <Field className="w-full sm:w-64">
          <Label>Sport</Label>
          <Select name="sport" value={view.sport ?? ''}
            onChange={(event) => void navigate(heatmapHref({ ...view, sport: (event.target.value || null) as Sport | null }))}>
            <option value="">All sports</option>
            {sports.map((sport) => <option key={sport} value={sport}>{SPORTS[sport].label}</option>)}
          </Select>
        </Field>
      </div>
      {shown.isError && shown.data === undefined && (
        <div className="mt-8"><Problem error={shown.error} retry={() => void shown.refetch()} /></div>
      )}
      {view.show === 'lines' && heatmap.data !== undefined && <Lines data={heatmap.data} view={view} />}
      {view.show === 'explored' && explored.data !== undefined && <Explored data={explored.data} view={view} />}
      {shown.data === undefined && shown.isPending && shown.fetchStatus !== 'idle' && <Text className="mt-8">Loading…</Text>}
    </div>
  )
}
