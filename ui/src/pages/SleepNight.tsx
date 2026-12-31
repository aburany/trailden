// A night's own view (`/sleep?night=2026-12-29`): the mat and the ResMed machine on one time line, and under it the numbers
// of each next to what is usual. Either alone looks finished: what the other lacks is one quiet sentence, or nothing when he
// has none of its nights. `NightOf` is the view without its heading: the page Sleep shows the last night of the card with it
// when there is no mat. No score, no goal, no advice and no colour that judges.
import { MoonIcon } from '@heroicons/react/20/solid'
import { useSleepNight, type SleepLine, type SleepMachineNight, type SleepOneNight } from '../api/sleep'
import { EmptyState } from '../blocks/empty-state'
import { Fold, HowItWorks } from '../blocks/fold'
import { Heading, Subheading } from '../catalyst/heading'
import { Text } from '../catalyst/text'
import { SLEEP_COLOURS } from '../chart/colours'
import { formatDay, isDay } from '../format/units'
import { BackLink } from '../layout/BackLink'
import { useTitle } from '../layout/titles'
import { Problem, RefreshProblem } from './Problem'
import { Facts, Large, MatNumbers, SMALL, STRONG, Settings } from './SleepParts'
import {
  KIND_NAMES, agreeText, apartText, beforeText, eventText, hourLabels, machineFacts, maskTimes, missingText, noneOfText, notWholeText, overlapText, rows, type Row,
} from './nightText'
import { besideText, comparedText, hours, usuallyText } from './sleepText'

const COLOUR: Record<string, string> = { in_bed: SLEEP_COLOURS.asleep, mask: SLEEP_COLOURS.mask }

/** One row of the line: its name and what it says, and its bars over the hours. Never thinner than 2 pixels: an event of
 * twenty seconds is a third of one on a phone. */
function LineRow({ row, line }: { row: Row; line: SleepLine }) {
  const colour = COLOUR[row.key]
  return (
    <div data-line-row={row.key} data-line-bars={row.bars.length}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-4">
        <p className={`text-sm/6 ${STRONG}`}>{row.name}</p>
        <p className={SMALL}>{row.says}{row.usually !== null && <span className="max-sm:hidden"> ({row.usually})</span>}</p>
      </div>
      <div role="img" aria-label={`${row.name}: ${row.says}`} className={`relative overflow-hidden rounded-sm bg-zinc-100 dark:bg-white/5 ${colour === undefined ? 'h-4' : 'h-6'}`}>
        {line.hours.map(({ at_s }) => (
          <span key={at_s} aria-hidden="true" className="absolute inset-y-0 w-px bg-zinc-950/10 dark:bg-white/10" style={{ left: `${(100 * at_s) / line.length_s}%` }} />
        ))}
        {row.bars.map((bar) => (
          <span key={bar.key} title={bar.title} data-bar={bar.pale ? 'pale' : ''}
            className={`absolute inset-y-0 min-w-0.5 ${colour === undefined ? 'bg-zinc-700 dark:bg-zinc-200' : 'rounded-xs'} ${bar.pale ? 'opacity-40' : ''}`}
            style={{ left: `${bar.left}%`, width: `${bar.width}%`, ...(colour === undefined ? {} : { backgroundColor: colour }) }} />
        ))}
      </div>
    </div>
  )
}

function Line({ line, night }: { line: SleepLine; night: SleepMachineNight }) {
  const none = noneOfText(night, line)
  const apart = apartText(night, line)
  const overlap = overlapText(night)
  const before = beforeText(night)
  return (
    <section className="mt-8 max-w-5xl" aria-label="The night on a time line" data-night-line={line.length_s}>
      <div className="space-y-3">
        {rows(line, night).map((row) => <LineRow key={row.key} row={row} line={line} />)}
      </div>
      <div aria-hidden="true" className="relative mt-1 h-5">
        {hourLabels(line).filter((one) => one.shown !== 'never').map(({ at_s, clock, shown }) => (
          <span key={at_s} data-hour={shown} style={{ left: `${(100 * at_s) / line.length_s}%` }}
            className={`absolute -translate-x-1/2 text-xs/5 text-zinc-500 tabular-nums dark:text-zinc-400 ${shown === 'wide' ? 'max-sm:hidden' : ''}`}>{clock}</span>
        ))}
      </div>
      {none !== null && <Text className="mt-2" data-none-of="">{none}</Text>}
      {apart !== null && <Text className="mt-2" data-apart="">{apart}</Text>}
      {before !== null && <Text className="mt-2 max-w-3xl" data-before="">{before}</Text>}
      {overlap !== null && <Text className="mt-2 max-w-3xl" data-overlap="">{overlap}</Text>}
    </section>
  )
}

function MachineNumbers({ line, night }: { line: SleepLine; night: SleepMachineNight }) {
  const { usual } = night
  const notWhole = notWholeText(night)
  return (
    <>
      <Large value={hours(night.use_s)} compared={comparedText('length', night.use_s, usual.use_s)} usually={usuallyText('length', usual.use_s)}
        data-mask={night.use_s}>With the mask on</Large>
      {line.mask.length > 0 && <Text data-mask-times={line.mask.length}>{maskTimes(line.mask)}</Text>}
      {notWhole !== null && <Text className="mt-4 max-w-xl" data-not-whole="">{notWhole}</Text>}
      <Facts facts={machineFacts(night)} half data-facts="machine" />
      {usual.use_s === null && <Text className="mt-4" data-no-usual="machine">What is usual for you shows here once there are 7 nights with the machine before one.</Text>}
      {night.whole && (
        <Text className="mt-4 max-w-xl">
          Events an hour, as the machine counts them: apneas and hypopneas in an hour with the mask on. Arousals are noted, not counted.
        </Text>
      )}
      {night.events.length > 0 && (
        <Fold title={night.events.length === 1 ? 'The one event' : `The ${night.events.length} events one by one`} className="mt-4" data-events={String(night.events.length)}>
          <ol className="mt-2 max-w-md space-y-0.5 pl-5">
            {night.events.map((one) => (
              <li key={`${one.kind} ${one.start}`} className={`flex justify-between gap-x-4 ${SMALL}`}><span>{KIND_NAMES[one.kind]}</span><span>{eventText(one)}</span></li>
            ))}
          </ol>
        </Fold>
      )}
    </>
  )
}

function How({ found }: { found: SleepOneNight }) {
  const { machine, mat } = found
  const agree = machine === null ? null : agreeText(machine)
  return (
    <HowItWorks className="mt-10">
      {agree !== null && (
        <>
          <p data-agree="">{agree}</p>
          <p>Each has a clock of its own, and both are drawn on one line. When the mask lies about an hour beside the time in bed night after night, one of the
            two clocks is an hour off. That moves the times, not how long the mask was on or how many events there were.</p>
        </>
      )}
      {agree !== null && <p>The time in bed is paler until you fell asleep. The mat doesn’t say when you woke up for the last time.</p>}
      {machine !== null && (
        <>
          <p>A mark goes from an event’s start to its end, and is never drawn thinner than you can see. An apnea is a stop in breathing, a hypopnea is
            shallower breathing, an arousal is a short waking that the machine takes from the breathing. All of them are its own estimates.</p>
          <p>The leak is the air that gets out beside the mask, in litres a minute.</p>
          <p>The machine’s day goes from noon to noon: a nap with the mask in the afternoon counts to the night after it.</p>
        </>
      )}
      {mat?.day.night && (
        <p>“Woke up in bed” leaves out the times you got up: those are “Got up”. The mat’s numbers are its own estimates{machine !== null && ' too'}.</p>
      )}
      <p>“Usual” is the middle half of the last 28 nights before this one (at least 7, none older than 90 days)
        {found.mat_since !== null && found.machine_until !== null && ', of the mat’s nights and of the machine’s apart'}. The difference is counted from the
        middle one.</p>
    </HowItWorks>
  )
}

/** Everything of a night but its heading and how it works. */
export function NightOf({ found }: { found: SleepOneNight }) {
  const { mat, machine, line } = found
  const night = mat?.day.night ?? null
  const both = night !== null && machine !== null
  const missing = missingText(found)
  return (
    <div data-night-view={found.day} data-has={[night === null ? '' : 'mat', machine === null ? '' : 'machine'].join(' ').trim()}>
      {line !== null && machine !== null && <Line line={line} night={machine} />}
      <div className={both ? 'mt-10 grid max-w-5xl gap-x-12 gap-y-10 lg:grid-cols-2' : 'mt-8'}>
        {mat !== null && night !== null && (
          <section aria-labelledby="night-mat" data-part="mat">
            <Subheading id="night-mat">The mat</Subheading>
            <MatNumbers last={mat} night={night} from half={both} />
          </section>
        )}
        {line !== null && machine !== null && (
          <section aria-labelledby="night-machine" data-part="machine">
            <Subheading id="night-machine">The machine</Subheading>
            <MachineNumbers line={line} night={machine} />
          </section>
        )}
      </div>
      {night === null && mat?.day.naps.map((nap) => <Text key={nap.start} className="mt-4" data-nap="">{besideText(nap)}, by the mat</Text>)}
      {missing !== null && (
        <Text className="mt-6 max-w-xl" data-missing="">{missing}{night === null && found.unreadable > 0 && <> <Settings>The settings</Settings> say what to do.</>}</Text>
      )}
    </div>
  )
}

/** The night of a day, asked for by itself. */
export function NightAsked({ day, how = false }: { day: string; how?: boolean }) {
  const query = useSleepNight(day)
  const found = query.data
  if (found === undefined) {
    return <div className="mt-8">{query.isError ? <Problem error={query.error} retry={() => void query.refetch()} /> : <Text>Loading…</Text>}</div>
  }
  if (found.mat === null && found.machine === null) {
    return (
      <EmptyState icon={MoonIcon} title="Nothing for this night" className="mt-10" data-empty="night">
        {missingText(found) ?? 'Neither the mat nor the machine has one for this day.'}
      </EmptyState>
    )
  }
  return (
    <>
      <RefreshProblem query={query} />
      <NightOf found={found} />
      {how && <How found={found} />}
    </>
  )
}

export function SleepNightPage({ day }: { day: string }) {
  const right = isDay(day)
  useTitle(right ? `Night to ${formatDay(day)}` : 'Sleep')
  return (
    <div data-sleep-night={right ? day : 'none'}>
      <BackLink fallback={right ? `/sleep?month=${day.slice(0, 7)}` : '/sleep'} />
      <Heading className="mt-4">{right ? `The night to ${formatDay(day)}` : 'Sleep'}</Heading>
      {right ? <NightAsked day={day} how /> : (
        <EmptyState icon={MoonIcon} title="No such night" className="mt-10" data-empty="night">The address doesn’t name a day.</EmptyState>
      )}
    </div>
  )
}
