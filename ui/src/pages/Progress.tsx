// The page "Progress" (batch 6): "am I getting better?", per sport, his most trained one first. One sentence, then the
// level over the years with its range (the main result), what the numbers can't see, and the comparisons with a year, three
// and five years ago, each with its range and its reasons. "Can't say" is an answer like any other. No score, no traffic
// light, no praise. The sentences are the server's; the numbers' words are progressText.ts.
import { ArrowTrendingUpIcon } from '@heroicons/react/20/solid'
import { Suspense } from 'react'
import { useProgress, type ProgressAnswer, type ProgressComparison, type ProgressSport } from '../api/progress'
import { EmptyState } from '../blocks/empty-state'
import { Fold, HowItWorks } from '../blocks/fold'
import { SportMark } from '../blocks/sport-mark'
import { Heading, Subheading } from '../catalyst/heading'
import { Text, TextLink } from '../catalyst/text'
import { PROGRESS_COLOURS } from '../chart/colours'
import { duration, formatDay } from '../format/units'
import { lazyPage } from '../lazyPage'
import { SPORTS } from '../sport'
import { Problem, RefreshProblem } from './Problem'
import { axis, chartText, paceThenText, rangeText, signed, stateText } from './progressText'

const ProgressChart = lazyPage(() => import('../chart/ProgressChart'))

const QUIET = 'text-sm/6 text-zinc-500 dark:text-zinc-400'

function StateNotice({ page }: { page: ProgressAnswer }) {
  const text = stateText(page)
  if (text === null) return null
  return (
    <p data-progress-state={page.files === 'read' ? page.state : page.files}
      className="mt-6 rounded-lg bg-zinc-50 px-4 py-3 text-sm/6 text-zinc-700 ring-1 ring-zinc-950/5 dark:bg-white/5 dark:text-zinc-300 dark:ring-white/10">
      {text}
    </p>
  )
}

function Legend() {
  return (
    <ul className="mt-1 flex flex-wrap gap-x-5 gap-y-1 text-sm/6 text-zinc-600 dark:text-zinc-400">
      <li className="flex items-center gap-x-2">
        <svg aria-hidden="true" viewBox="0 0 24 6" className="h-1.5 w-6 flex-none"><line x1="0" y1="3" x2="24" y2="3" stroke={PROGRESS_COLOURS.level} strokeWidth="2.5" /></svg>
        Your level
      </li>
      <li className="flex items-center gap-x-2">
        <svg aria-hidden="true" viewBox="0 0 24 12" className="h-3 w-6 flex-none"><rect width="24" height="12" fill={PROGRESS_COLOURS.range} /></svg>
        Range
      </li>
    </ul>
  )
}

function Compared({ comparison, paceNow }: { comparison: ProgressComparison; paceNow: number | null }) {
  const range = rangeText(comparison)
  const pace = paceThenText(paceNow, comparison)
  return (
    <li className="py-3" data-against={comparison.against} data-word={comparison.has_word ? '' : undefined}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-6">
        <p className="text-sm/6 font-medium text-zinc-950 dark:text-white">{comparison.words}</p>
        {comparison.change !== null && (
          <p className="text-sm/6 text-zinc-950 tabular-nums dark:text-white" data-comparison-change="">
            {signed(comparison.change)}{range !== null && <span className="text-zinc-500 dark:text-zinc-400"> (range {range})</span>}
          </p>
        )}
      </div>
      {pace !== null && <p className={`${QUIET} tabular-nums`}>{pace}</p>}
      {comparison.why_not !== null && <p className={QUIET} data-why-not="">{comparison.why_not}</p>}
      {comparison.reasons.length > 0 && (
        <Fold title="What this rests on" className="mt-1" data-reasons={comparison.against}>
          <ul className={`mt-1 list-disc space-y-1 pl-9 ${QUIET}`}>
            {comparison.reasons.map((reason, i) => (
              <li key={i}>
                {reason.workout_id !== null && <><TextLink href={`/workouts/${reason.workout_id}`}>{formatDay(reason.day)}</TextLink>: </>}
                {reason.text}
              </li>
            ))}
          </ul>
        </Fold>
      )}
    </li>
  )
}

function SportSection({ found }: { found: ProgressSport }) {
  const id = `progress-${found.sport}`
  const name = SPORTS[found.sport].label
  return (
    <section aria-labelledby={id} className="mt-10 border-t border-zinc-950/10 pt-8 first-of-type:mt-6 dark:border-white/10"
      data-progress-sport={found.sport} data-word={found.has_word ? '' : undefined}>
      <Subheading id={id} className="flex items-center gap-x-2"><SportMark sport={found.sport} />{name}</Subheading>
      <p className="mt-1 text-xl/8 font-semibold text-zinc-950 dark:text-white" data-headline="">{found.headline}</p>
      {found.pace_s_per_100m !== null && (
        <p className="text-sm/6 text-zinc-700 tabular-nums dark:text-zinc-300" data-pace-now="">
          {duration(found.pace_s_per_100m)} per 100 m, the middle of your swims in the 90 days before {formatDay(found.told_for)}
        </p>
      )}
      {found.no_words !== null && <Text className="mt-1 max-w-2xl" data-no-words="">{found.no_words}</Text>}
      <div className="mt-4">
        <Suspense fallback={<div className="h-64 w-full rounded-lg bg-zinc-50 sm:h-72 dark:bg-white/5" data-chart="loading" />}>
          <ProgressChart line={found.line} paceNow={found.pace_s_per_100m} label={`${name}: your level over the years with its range`} />
        </Suspense>
        <Legend />
      </div>
      <p className={`mt-1 max-w-2xl ${QUIET}`} data-chart-text="">
        {chartText(found)}{axis(found.line).cut && ' Where the range is widest it is cut off.'}
      </p>
      <ul className="mt-3 max-w-2xl space-y-1 text-sm/6 text-zinc-700 dark:text-zinc-300" data-notes={found.notes.length}>
        {found.notes.map((note) => <li key={note}>{note}</li>)}
      </ul>
      {found.comparisons.length > 0 && (
        <ul className="mt-4 max-w-2xl divide-y divide-zinc-950/5 dark:divide-white/5" aria-label={`${name}, compared`} data-comparisons={found.comparisons.length}>
          {found.comparisons.map((one) => <Compared key={one.against} comparison={one} paceNow={found.pace_s_per_100m} />)}
        </ul>
      )}
    </section>
  )
}

export default function Progress() {
  const query = useProgress()
  const page = query.data
  if (page === undefined) {
    return (
      <>
        <Heading>Progress</Heading>
        <div className="mt-8">
          {query.isError ? <Problem error={query.error} retry={() => void query.refetch()} /> : <Text>Loading…</Text>}
        </div>
      </>
    )
  }
  const nothing = page.sports.length === 0 && page.too_few.length === 0
  return (
    <div data-progress-page={page.sports.length}>
      <RefreshProblem query={query} />
      <Heading>Progress</Heading>
      {page.sports.length > 0 && <Text className="mt-1">Are you getting better? Told once a week, each Monday.</Text>}
      <StateNotice page={page} />
      {nothing && stateText(page) === null && (
        <EmptyState icon={ArrowTrendingUpIcon} title="Nothing to compare yet" className="mt-10" data-empty="progress">
          Runs, rides, pool swims and hikes show here once there are enough of them.
        </EmptyState>
      )}
      {page.sports.map((found) => <SportSection key={found.sport} found={found} />)}
      {page.too_few.length > 0 && (
        <section className="mt-10 max-w-2xl border-t border-zinc-950/10 pt-6 dark:border-white/10" aria-label="Too few workouts" data-too-few={page.too_few.length}>
          {page.too_few.map(({ sport, text }) => <Text key={sport}>{text}</Text>)}
        </section>
      )}
      {!nothing && (
        <HowItWorks className="mt-8">
          <p>A swim is told by its pace, a run or a ride by what you do at the same heart rate, a hike by how strongly you walk
            uphill. Only steady parts of workouts that can be compared count, so many workouts are left out.</p>
          <p>The range holds your true level about 4 times in 5. It is wide where there were few workouts. In a long break the line
            stops: nobody knows your level then.</p>
          <p>A word comes only when the range is clear of “the same” and it has held for four weeks. “No clear change” means just
            that: it can still have gone up or down inside the range.</p>
          <p>Before a sport gets words, its ranges are checked on your own past. Workouts marked “Not training” are left out.</p>
        </HowItWorks>
      )}
    </div>
  )
}
