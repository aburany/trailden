// The page "Sleep": last night (how long, from when to when, its stages as one bar, wake-ups, heart rate, breathing) next to
// what is usual for him, with a line on what was unusual, a chart of the nights with each day's training load under them (the address says how far back),
// one of the nights with the ResMed machine when there are any, and the nights of a month, each a link to its own view
// (`?night=`, SleepNight.tsx). Last night not here yet in his morning: the page asks for it, once as it opens. More and
// less, later and earlier, never good or bad: no score, no goal, no advice and no colour that judges.
import { MoonIcon } from '@heroicons/react/20/solid'
import { Suspense, useMemo } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import { useLook, useSleep, useSleepMonth, type Sleep as SleepData, type SleepLatest, type SleepNight } from '../api/sleep'
import { ButtonGroup } from '../blocks/button-group'
import { EmptyState } from '../blocks/empty-state'
import { HowItWorks } from '../blocks/fold'
import { StackedList, StackedListItem, StackedListLink } from '../blocks/stacked-list'
import { Button } from '../catalyst/button'
import { Heading, Subheading } from '../catalyst/heading'
import { Select } from '../catalyst/select'
import { Text, TextLink } from '../catalyst/text'
import { daysFromTo, formatDay, formatMonth, type Day } from '../format/units'
import { useTitle } from '../layout/titles'
import { lazyPage } from '../lazyPage'
import { Problem, RefreshProblem } from './Problem'
import { NightAsked, SleepNightPage } from './SleepNight'
import { AMBER, MatNumbers, PLAIN, SMALL, STRONG, Settings } from './SleepParts'
import { Remark } from './SleepRemark'
import { eventsText, machineLine, machineMonthText, machinePlots, machineShown } from './nightText'
import {
  RANGES, besideText, fromTo, hours, monthOf, monthText, monthsByYear, nightLine, nightName, rangeKey, shown, situationText, sleepPlots, type Plots,
} from './sleepText'

const capital = (words: string) => words.charAt(0).toUpperCase() + words.slice(1)
const nightHref = (day: Day) => `/sleep?night=${day}`
const SleepChart = lazyPage(() => import('../chart/SleepChart'))

/** What needs saying before the numbers: last night isn't here, or something doesn't work. */
function Notices({ page }: { page: SleepData }) {
  const { situation, running } = page.now
  // Without a night of the mat the empty state says it, or, with the machine's nights in its place, this does. Someone who
  // has only the machine hears nothing of a mat.
  const here = page.last !== null || (page.machine !== null && page.unreadable === 0 && situation !== 'not_connected')
  const said = here ? situationText(page.now, true) : null
  return (
    <>
      {said !== null && (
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

function LastNight({ page, last, night }: { page: SleepData; last: SleepLatest; night: SleepNight }) {
  const { day } = last
  const place = daysFromTo(page.first, day.day) - 1
  return (
    <section className="mt-8" aria-labelledby="last-night" data-last-night={day.day}>
      <Subheading id="last-night">{nightName(day.day, page.today)}</Subheading>
      <Remark remark={last.remark} className="mt-2" />
      <MatNumbers last={last} night={night} from={day.day !== page.today} />
      {page.machine?.mask_s[place] != null && (
        <Text className="mt-4"><TextLink href={nightHref(day.day)} data-see-both="">See this night with the machine’s</TextLink></Text>
      )}
    </section>
  )
}

/** Without a night of the mat: the last one on the machine's card, as its own page shows it. */
function MachinesLast({ day, today }: { day: Day; today: Day }) {
  return (
    <section className="mt-8" aria-labelledby="last-night" data-machines-last={day}>
      <Subheading id="last-night">{nightName(day, today)}{day !== today && ', the last one from the machine’s card'}</Subheading>
      <NightAsked day={day} />
    </section>
  )
}

/** One chart of the nights in the range, or a word when it has none. */
function Chart({ data, empty }: { data: Plots; empty: string }) {
  if (data.top.bars.every((one) => one === null)) {
    return <EmptyState icon={MoonIcon} title={empty} className="mt-6" data-empty="range">Choose a longer range.</EmptyState>
  }
  return (
    <div className="mt-6">
      <Suspense fallback={<div className="h-88 w-full rounded-lg bg-zinc-50 sm:h-96 dark:bg-white/5" data-chart="loading" />}>
        <SleepChart data={data} />
      </Suspense>
    </div>
  )
}

/** The nights of one month: any that has one from the list, or the one before or after. The list shows the month asked for at
 * once, the nights once they are there. */
function Months({ page, asked, range }: { page: SleepData; asked: string | null; range: string }) {
  const navigate = useNavigate()
  const { month, earlier, later } = monthOf(page.months, asked)
  const query = useSleepMonth(month)
  const found = query.data
  if (month === null) return null
  const href = (to: string) => `/sleep?range=${range}&month=${to}`
  const summaries = found === undefined ? [] : [monthText(found), machineMonthText(found)].filter((one) => one !== null)
  return (
    <section className="mt-12 max-w-3xl" aria-labelledby="nights-heading" data-month={found?.month ?? 'loading'}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Subheading id="nights-heading">Night by night</Subheading>
        <div className="flex flex-wrap gap-2">
          <div className="w-44 shrink-0">
            <Select name="month" aria-label="Month" value={month} onChange={(event) => void navigate(href(event.target.value))}>
              {monthsByYear(page.months).map(({ year, months }) => (
                <optgroup key={year} label={year}>
                  {months.map((one) => <option key={one} value={one}>{formatMonth(one)}</option>)}
                </optgroup>
              ))}
            </Select>
          </div>
          {earlier !== null ? <Button outline href={href(earlier)} data-earlier={earlier}>Earlier</Button> : <Button outline disabled>Earlier</Button>}
          {later !== null ? <Button outline href={href(later)} data-later={later}>Later</Button> : <Button outline disabled>Later</Button>}
        </div>
      </div>
      {found === undefined ? (
        <div className="mt-4">{query.isError ? <Problem error={query.error} retry={() => void query.refetch()} /> : <Text>Loading…</Text>}</div>
      ) : (
        <>
          {query.isError && <div className="mt-4"><RefreshProblem query={query} /></div>}
          {summaries.map((one) => <Text key={one} className="mt-1" data-month-says="">{one}</Text>)}
          <StackedList className="mt-3" data-nights={found.days.length}>
            {found.days.map(({ day, night, naps, machine }) => (
              <StackedListItem key={day} data-night={day}>
                <div className="w-full min-w-0">
                  <div className="flex items-start justify-between gap-x-4">
                    <div className="min-w-0">
                      <StackedListLink href={nightHref(day)} className={`text-sm/6 ${STRONG}`}><time dateTime={day}>{formatDay(day)}</time></StackedListLink>
                      {night !== null && <p className={SMALL}>{nightLine(night)}</p>}
                    </div>
                    {night !== null ? (
                      <div className="flex-none text-right">
                        <p className={`text-sm/6 ${STRONG}`}>{hours(night.asleep_s)}</p>
                        <p className={SMALL}>{fromTo(night)}</p>
                      </div>
                    ) : machine !== null && page.last === null ? (
                      <p className={`flex-none text-sm/6 ${STRONG}`}>{hours(machine.use_s)}</p>
                    ) : <p className={`flex-none ${SMALL}`}>{machine !== null ? 'Only the machine' : 'No night'}</p>}
                  </div>
                  {naps.map((nap) => <p key={nap.start} className={SMALL} data-nap="">{besideText(nap)}</p>)}
                  {machine !== null && <p className={SMALL} data-machine-line="">{page.last === null ? capital(eventsText(machine)) : machineLine(machine)}</p>}
                </div>
              </StackedListItem>
            ))}
          </StackedList>
        </>
      )}
    </section>
  )
}

function How({ mat, machine }: { mat: boolean; machine: boolean }) {
  return (
    <HowItWorks className="mt-8">
      <p>A night belongs to the day you wake up on.{mat && ' The load under it is that day’s: the training that came after the night.'}</p>
      <p>“Usual” is the middle half of your last 28 nights before this one (at least 7, none older than 90 days): a quarter of them lie below it, a
        quarter above. The difference is counted from the middle one.</p>
      {mat && (
        <>
          <p>The line on top looks at how long you slept, your heart rate and your breathing: “unusual” is as far off as about 1 in 10 of the same nights
            (at least 20 of them), and by at least 30 minutes, 3 beats or 1 breath a minute. A hard day is one of the two days before with a training load
            in the highest quarter of your training days of the last 90 days. The line says what was there, not that one came from the other, and it is
            not a medical reading.</p>
          <p>Two parts of a night with an hour or less between them are one night. Under three hours of sleep that end between 10:00 and
            midnight are a nap. A nap, and any other sleep of the day beside the night, is listed and not counted in the night.</p>
          <p>“Woke up in bed” leaves out the times you got up: those are “Got up”.</p>
          <p>The numbers are the mat’s own estimates. Times are on the clock of the place you slept at.</p>
        </>
      )}
      {machine && (
        <p>The machine’s nights come from its card: hours with the mask on, and apneas and hypopneas in an hour of them, as the machine counts them.
          A week’s events are over all its hours. A night that could not be read as a whole has its hours, and no events an hour. The machine’s day goes
          from noon to noon: a nap with the mask in the afternoon counts to the night after it, and shows with it.</p>
      )}
    </HowItWorks>
  )
}

/** The nights, or with `?night=` one of them. */
export default function Sleep() {
  const [params] = useSearchParams()
  const night = params.get('night')
  return night === null ? <Nights params={params} /> : <SleepNightPage key={night} day={night} />
}

function Nights({ params }: { params: URLSearchParams }) {
  const range = rangeKey(params.get('range'))
  const month = params.get('month')
  const query = useSleep()
  const page = query.data
  useTitle('Sleep')
  useLook(page?.now, query.dataUpdatedAt)
  const drawn = useMemo(() => (page === undefined ? null : {
    mat: page.last === null ? null : sleepPlots(shown(page, range)),
    machine: page.machine === null ? null : machinePlots(machineShown({ ...page, machine: page.machine }, range)),
  }), [page, range])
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
  const { last, now, machine } = page
  return (
    <div data-sleep-page={range} data-situation={now.situation}>
      <RefreshProblem query={query} />
      <Heading>Sleep</Heading>
      <Notices page={page} />
      {last?.day.night ? <LastNight page={page} last={last} night={last.day.night} />
        : machine !== null ? <MachinesLast day={machine.latest} today={page.today} />
          : page.unreadable === 0 && (
            <EmptyState icon={MoonIcon} title="No nights yet" className="mt-10" data-empty="sleep" data-running={String(now.running)}>
              {situationText(now, false)}
              {now.situation === 'not_connected' && <> <TextLink href="/settings">Connect it in the settings.</TextLink></>}
              {now.situation === 'refused' && <> <TextLink href="/settings">The settings say what to do.</TextLink></>}
            </EmptyState>
          )}
      {(drawn.mat !== null || drawn.machine !== null) && (
        <section className="mt-12" aria-labelledby="chart-heading">
          <Subheading id="chart-heading">{drawn.mat !== null ? 'Nights and training' : 'Looking back'}</Subheading>
          <div className="mt-3">
            <ButtonGroup label="The nights shown" chosen={range} data-ranges=""
              choices={RANGES.map(({ key, label }) => ({ key, label, href: `/sleep?${new URLSearchParams({ range: key, ...(month === null ? {} : { month }) })}` }))} />
          </div>
          {drawn.mat !== null && <Chart data={drawn.mat} empty="No night in these days" />}
          {drawn.machine !== null && (
            <>
              {drawn.mat !== null && <Subheading level={3} className="mt-10">With the machine</Subheading>}
              <Chart data={drawn.machine} empty="No night with the machine in these days" />
            </>
          )}
        </section>
      )}
      <Months page={page} asked={month} range={range} />
      {(last !== null || machine !== null) && <How mat={last !== null} machine={machine !== null} />}
    </div>
  )
}
