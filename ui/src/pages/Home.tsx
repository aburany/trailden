// Home: the page he opens each morning. One question, `GET home` (api/home.ts): what needs him, this week next to the
// usual one, fitness, the sports with a word on the page "Progress", the latest workouts, new records, and the streak.
// These are fixed; below them stand the cards he chose (HomeCards.tsx). In the entry chunk, so it loads no chart
// library. The account's facts are in Settings (AccountFacts.tsx).
import { QueueListIcon } from '@heroicons/react/20/solid'
import { useHome } from '../api/home'
import { useMe } from '../api/me'
import { useLook } from '../api/sleep'
import { useOpenOffersBeside } from '../api/thresholds'
import { EmptyState } from '../blocks/empty-state'
import { Heading } from '../catalyst/heading'
import { Text } from '../catalyst/text'
import { formatDay } from '../format/units'
import { HomeCards } from './HomeCards'
import { HomeFitness } from './HomeFitness'
import { HomeNotes, LatestWorkouts, MilestoneLines, NewRecords, ProgressLines, Streak } from './HomeLists'
import { HomeWeek } from './HomeWeek'
import { homeNotes, lateNote, plural } from './homeText'
import { Problem, RefreshProblem } from './Problem'

/** No workout yet: what to expect, and whether files are on their way. */
function Empty() {
  const counts = useMe().data?.counts
  return (
    <EmptyState icon={QueueListIcon} title="No workouts yet" className="mt-8" data-empty="workouts">
      Your week, your fitness and your records show here once files are imported and worked out.
      {counts !== undefined && counts.files_waiting > 0 && ` ${plural(counts.files_waiting, 'file')} ${counts.files_waiting === 1 ? 'waits' : 'wait'} for the worker.`}
      {counts !== undefined && counts.files_failed > 0 && ` ${plural(counts.files_failed, 'file')} could not be read.`}
    </EmptyState>
  )
}

export default function Home() {
  const query = useHome()
  const home = query.data
  // In his morning, with last night not here yet: opening Home asks for it, whether or not its card is shown.
  useLook(home?.sleep, query.dataUpdatedAt)
  const empty = home === undefined || home.latest.length === 0
  // Working the suggestions out takes about as long as all of Home: asked beside the page, once it shows.
  const offers = useOpenOffersBeside(!empty)
  if (query.isPending) return <Text>Loading…</Text>
  if (home === undefined) return <Problem error={query.error} retry={() => void query.refetch()} />
  return (
    <div data-page="home" data-today={home.today}>
      <RefreshProblem query={query} />
      <Heading>{formatDay(home.today)}</Heading>
      {empty ? <Empty /> : (
        <>
          {home.outdated && (
            <p data-home-outdated="" className="mt-6 rounded-lg bg-zinc-50 px-4 py-3 text-sm/6 text-zinc-700 ring-1 ring-zinc-950/5 dark:bg-white/5 dark:text-zinc-300 dark:ring-white/10">
              Some of these numbers are missing or come from an older version of the app&apos;s maths:{' '}
              {home.pending ? 'they are being worked out.' : 'the next update works them out.'}
            </p>
          )}
          <HomeNotes notes={homeNotes({ recordsToCheck: home.records_to_check, syncFailing: home.sync_failing, withingsFailing: home.withings_failing })} late={lateNote(offers.data?.items.length ?? 0)} />
          <div className="grid grid-cols-1 gap-x-12 gap-y-12 lg:grid-cols-2">
            <div className="lg:col-span-2"><HomeWeek week={home.week} /></div>
            <div className="lg:col-span-2"><HomeFitness chart={home.fitness} today={home.today} /></div>
            {home.progress.length > 0 && <div className="lg:col-span-2"><ProgressLines lines={home.progress} /></div>}
            {home.milestones.length > 0 && <div className="lg:col-span-2"><MilestoneLines reached={home.milestones} days={home.records_days} /></div>}
            <LatestWorkouts workouts={home.latest} />
            <NewRecords rows={home.records} more={home.records_more} days={home.records_days} />
            <div className="lg:col-span-2"><Streak home={home} /></div>
          </div>
          {/* A new day is a new Home: a suggestion that waited may show then. */}
          <HomeCards key={home.today} cards={home.cards} sleep={home.sleep} today={home.today} />
        </>
      )}
    </div>
  )
}
