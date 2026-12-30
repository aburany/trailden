// The page "Sleep": last night (how long, from when to when, its stages as one bar, wake-ups, heart rate, breathing) next to
// what is usual for him, a chart of the nights with each day's training load under them (the address says how far back),
// and the nights of a month. Last night not here yet in his morning: the page asks for it, once as it opens. More and less,
// later and earlier, never good or bad: no score, no goal, no advice and no colour that judges.
import { MoonIcon } from '@heroicons/react/20/solid'
import { Suspense, useMemo } from 'react'
import { useSearchParams } from 'react-router'
import { useLook, useSleep, useSleepMonth, type Sleep as SleepData, type SleepLast, type SleepNight } from '../api/sleep'
import { ButtonGroup } from '../blocks/button-group'
import { EmptyState } from '../blocks/empty-state'
import { Fold, HowItWorks } from '../blocks/fold'
import { StackedList } from '../blocks/stacked-list'
import { Button } from '../catalyst/button'
import { Heading, Subheading } from '../catalyst/heading'
import { Link } from '../catalyst/link'
import { Text, TextLink } from '../catalyst/text'
import { SLEEP_COLOURS } from '../chart/colours'
import { formatDay, formatMonth } from '../format/units'
import { lazyPage } from '../lazyPage'
import { Problem, RefreshProblem } from './Problem'
import {
  RANGES, besideText, comparedText, fromTo, hours, mainFacts, monthOf, monthText, moreFacts, nightLine, nightName, noUsualText,
  rangeKey, shown, situationText, stages, usuallyText, type Fact,
} from './sleepText'

const SleepChart = lazyPage(() => import('../chart/SleepChart'))
const NOTICE = 'mt-6 max-w-xl rounded-lg px-4 py-3 text-sm/6 ring-1'
const PLAIN = `${NOTICE} bg-zinc-50 text-zinc-700 ring-zinc-950/5 dark:bg-white/5 dark:text-zinc-300 dark:ring-white/10`
const AMBER = `${NOTICE} bg-amber-50 text-amber-900 ring-amber-600/20 dark:bg-amber-400/10 dark:text-amber-200 dark:ring-amber-400/20`
const SMALL = 'text-sm/6 text-zinc-500 tabular-nums dark:text-zinc-400'
const STRONG = 'font-medium text-zinc-950 tabular-nums dark:text-white'

const Settings = ({ children }: { children: string }) => <Link href="/settings" className="font-medium underline">{children}</Link>

/** What needs saying before the numbers: last night isn't here, or something doesn't work. */
function Notices({ page }: { page: SleepData }) {
  const said = situationText(page.now, page.last !== null)
  const { situation, running } = page.now
  return (
    <>
      {said !== null && page.last !== null && (
        <p role="status" className={situation === 'refused' ? AMBER : PLAIN} data-sleep-says={situation} data-running={String(running)}>
          {said}{(situation === 'refused' || situation === 'not_connected') && <> <Settings>To the settings</Settings></>}
        </p>
      )}
      {page.now.failing && (
        <p role="status" className={AMBER} data-sleep-failing="">
          {situation === 'here' ? 'Not everything about your nights could be fetched.' : 'Your nights could not be fetched for more than a day.'}{' '}
          <Settings>The settings</Settings> say why.
        </p>
      )}
      {page.unreadable > 0 && (
        <p role="status" className={AMBER} data-sleep-unreadable={page.unreadable}>
          {page.unreadable === 1 ? '1 night is' : `${page.unreadable} nights are`} stored but can’t be read, so {page.unreadable === 1 ? 'it isn’t' : 'they aren’t'} shown
          here. <Settings>The settings</Settings> say what to do.
        </p>
      )}
    </>
  )
}

function Facts({ facts, ...data }: { facts: Fact[] } & { [key: `data-${string}`]: string }) {
  return (
    <dl {...data} className="mt-6 grid max-w-3xl grid-cols-2 gap-x-6 gap-y-4 sm:grid-cols-3">
      {facts.map(({ key, name, value, compared, usually }) => (
        <div key={key} data-fact={key} className="min-w-0">
          <dt className="text-sm/6 text-zinc-500 dark:text-zinc-400">{name}</dt>
          <dd className={`text-base/7 ${STRONG}`}>{value}</dd>
          {compared !== null && <dd className="text-sm/6 text-zinc-700 dark:text-zinc-300" data-compared="">{compared}</dd>}
          {usually !== null && <dd className={SMALL}>{usually}</dd>}
        </div>
      ))}
    </dl>
  )
}

/** The night's stages as one bar, and under it each with its name, its length and what is usual. */
function Stages({ last, night }: { last: SleepLast; night: SleepNight }) {
  const found = stages(last, night)
  if (found.length === 0) return null
  return (
    <div className="mt-6 max-w-3xl" data-stages={found.map((one) => one.stage).join(' ')}>
      <div role="img" aria-label={`The stages of the night: ${found.map((one) => `${one.name} ${one.value}`).join(', ')}`}
        className="flex h-6 gap-0.5 overflow-hidden rounded-md">
        {found.filter((one) => one.share > 0).map((one) => (
          <span key={one.stage} title={`${one.name}: ${one.value}`} data-stage-bar={one.stage} className="h-full min-w-0.5"
            style={{ width: `${one.share}%`, backgroundColor: SLEEP_COLOURS[one.stage] }} />
        ))}
      </div>
      <dl className="mt-3 grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-4">
        {found.map((one) => (
          <div key={one.stage} data-stage={one.stage}>
            <dt className="flex items-center gap-x-2 text-sm/6 text-zinc-500 dark:text-zinc-400">
              <span aria-hidden="true" className="size-2.5 flex-none rounded-xs" style={{ backgroundColor: SLEEP_COLOURS[one.stage] }} />{one.name}
            </dt>
            <dd className={`text-base/7 ${STRONG}`}>{one.value}</dd>
            {one.usually !== null && <dd className={SMALL}>{one.usually}</dd>}
          </div>
        ))}
      </dl>
    </div>
  )
}

function LastNight({ page, last, night }: { page: SleepData; last: SleepLast; night: SleepNight }) {
  const { day, usual } = last
  const compared = comparedText('length', night.asleep_s, usual.asleep_s)
  const more = moreFacts(last, night)
  const none = noUsualText(usual)
  return (
    <section className="mt-8" aria-labelledby="last-night" data-last-night={day.day}>
      <Subheading id="last-night">{nightName(day.day, page.today)}</Subheading>
      <p className="mt-2 text-4xl/10 font-semibold tracking-tight text-zinc-950 tabular-nums dark:text-white" data-asleep={night.asleep_s}>
        {hours(night.asleep_s)}
      </p>
      <Text className="mt-1">
        Asleep{compared !== null && <>, <span className="text-zinc-950 dark:text-white" data-compared="asleep">{compared}</span> ({usuallyText('length', usual.asleep_s)})</>}
      </Text>
      {day.day === page.today && <Text>{fromTo(night)}</Text>}
      {day.day !== page.today && <Text>From {fromTo(night)}</Text>}
      {night.parts > 1 && <Text data-parts={night.parts}>In {night.parts} parts: the time up in between counts as awake.</Text>}
      {day.naps.map((nap) => <Text key={nap.start} data-nap="">{besideText(nap)}, not counted in the night</Text>)}
      <Stages last={last} night={night} />
      <Facts facts={mainFacts(last, night)} data-facts="main" />
      {none !== null && <Text className="mt-4" data-no-usual="">{none}</Text>}
      {more.length > 0 && <Fold title="More numbers" className="mt-4" data-more-numbers=""><Facts facts={more} data-facts="more" /></Fold>}
    </section>
  )
}

function Months({ page, asked, range }: { page: SleepData; asked: string | null; range: string }) {
  const { month, earlier, later } = monthOf(page.months, asked)
  const query = useSleepMonth(month)
  const found = query.data
  if (month === null) return null
  const href = (to: string) => `/sleep?range=${range}&month=${to}`
  const summary = found === undefined ? null : monthText(found)
  return (
    <section className="mt-12 max-w-3xl" aria-labelledby="nights-heading" data-month={found?.month ?? 'loading'}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Subheading id="nights-heading">{formatMonth(found?.month ?? month)}</Subheading>
        <div className="flex gap-x-2">
          {earlier !== null ? <Button outline href={href(earlier)} data-earlier={earlier}>Earlier</Button> : <Button outline disabled>Earlier</Button>}
          {later !== null ? <Button outline href={href(later)} data-later={later}>Later</Button> : <Button outline disabled>Later</Button>}
        </div>
      </div>
      {found === undefined ? (
        <div className="mt-4">{query.isError ? <Problem error={query.error} retry={() => void query.refetch()} /> : <Text>Loading…</Text>}</div>
      ) : (
        <>
          {query.isError && <div className="mt-4"><RefreshProblem query={query} /></div>}
          {summary !== null && <Text className="mt-1" data-month-says="">{summary}</Text>}
          <StackedList className="mt-3" data-nights={found.days.length}>
            {found.days.map(({ day, night, naps }) => (
              <li key={day} className="flex items-start justify-between gap-x-4 py-3" data-night={day}>
                <div className="min-w-0">
                  <p className={`text-sm/6 ${STRONG}`}><time dateTime={day}>{formatDay(day)}</time></p>
                  {night !== null && <p className={SMALL}>{nightLine(night)}</p>}
                  {naps.map((nap) => <p key={nap.start} className={SMALL} data-nap="">{besideText(nap)}</p>)}
                </div>
                {night !== null ? (
                  <div className="flex-none text-right">
                    <p className={`text-sm/6 ${STRONG}`}>{hours(night.asleep_s)}</p>
                    <p className={SMALL}>{fromTo(night)}</p>
                  </div>
                ) : <p className={`flex-none ${SMALL}`}>No night</p>}
              </li>
            ))}
          </StackedList>
        </>
      )}
    </section>
  )
}

export default function Sleep() {
  const [params] = useSearchParams()
  const range = rangeKey(params.get('range'))
  const month = params.get('month')
  const query = useSleep()
  const page = query.data
  useLook(page?.now, query.dataUpdatedAt)
  const drawn = useMemo(() => (page === undefined ? null : shown(page, range)), [page, range])
  if (page === undefined || drawn === null) {
    return (
      <>
        <Heading>Sleep</Heading>
        <div className="mt-8">
          {query.isError ? <Problem error={query.error} retry={() => void query.refetch()} /> : <Text>Loading…</Text>}
        </div>
      </>
    )
  }
  const { last, now } = page
  return (
    <div data-sleep-page={range} data-situation={now.situation}>
      <RefreshProblem query={query} />
      <Heading>Sleep</Heading>
      <Notices page={page} />
      {last?.day.night ? <LastNight page={page} last={last} night={last.day.night} /> : page.unreadable === 0 && (
        <EmptyState icon={MoonIcon} title="No nights yet" className="mt-10" data-empty="sleep" data-running={String(now.running)}>
          {situationText(now, false)}
          {now.situation === 'not_connected' && <> <TextLink href="/settings">Connect it in the settings.</TextLink></>}
          {now.situation === 'refused' && <> <TextLink href="/settings">The settings say what to do.</TextLink></>}
        </EmptyState>
      )}
      {last !== null && (
        <section className="mt-12" aria-labelledby="chart-heading">
          <Subheading id="chart-heading">Nights and training</Subheading>
          <div className="mt-3">
            <ButtonGroup label="The nights shown" chosen={range} data-ranges=""
              choices={RANGES.map(({ key, label }) => ({ key, label, href: `/sleep?${new URLSearchParams({ range: key, ...(month === null ? {} : { month }) })}` }))} />
          </div>
          {drawn.asleep.every((one) => one === null) ? (
            <EmptyState icon={MoonIcon} title="No night in these days" className="mt-6" data-empty="range">Choose a longer range.</EmptyState>
          ) : (
            <div className="mt-6">
              <Suspense fallback={<div className="h-88 w-full rounded-lg bg-zinc-50 sm:h-96 dark:bg-white/5" data-chart="loading" />}>
                <SleepChart data={drawn} />
              </Suspense>
            </div>
          )}
        </section>
      )}
      <Months page={page} asked={month} range={range} />
      {last !== null && (
        <HowItWorks className="mt-8">
          <p>A night belongs to the day you wake up on. The load under it is that day’s: the training that came after the night.</p>
          <p>“Usual” is the middle half of your last 28 nights before this one (at least 7, none older than 90 days): a quarter of them lie below
            it, a quarter above. The difference is counted from the middle one.</p>
          <p>Two parts of a night with an hour or less between them are one night. Under three hours of sleep that end between 10:00 and
            midnight are a nap. A nap, and any other sleep of the day beside the night, is listed and not counted in the night.</p>
          <p>“Woke up in bed” leaves out the times you got up: those are “Got up”.</p>
          <p>The numbers are the mat’s own estimates. Times are on the clock of the place you slept at.</p>
        </HowItWorks>
      )}
    </div>
  )
}
