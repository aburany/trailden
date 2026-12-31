// What the page "Sleep" and a night's own view share: the mat's numbers of a night, and how a number stands next to the
// usual one.
import type { ReactNode } from 'react'
import type { SleepLast, SleepNight } from '../api/sleep'
import { Fold } from '../blocks/fold'
import { Link } from '../catalyst/link'
import { Text } from '../catalyst/text'
import { SLEEP_COLOURS } from '../chart/colours'
import { besideText, comparedText, fromTo, hours, mainFacts, moreFacts, noUsualText, stages, usuallyText, type Fact } from './sleepText'

const NOTICE = 'mt-6 max-w-xl rounded-lg px-4 py-3 text-sm/6 ring-1'
export const PLAIN = `${NOTICE} bg-zinc-50 text-zinc-700 ring-zinc-950/5 dark:bg-white/5 dark:text-zinc-300 dark:ring-white/10`
export const AMBER = `${NOTICE} bg-amber-50 text-amber-900 ring-amber-600/20 dark:bg-amber-400/10 dark:text-amber-200 dark:ring-amber-400/20`
export const SMALL = 'text-sm/6 text-zinc-500 tabular-nums dark:text-zinc-400'
export const STRONG = 'font-medium text-zinc-950 tabular-nums dark:text-white'

export const Settings = ({ children }: { children: string }) => <Link href="/settings" className="font-medium underline">{children}</Link>

/** `half`: in one of two columns, so two in a row on any screen. */
export function Facts({ facts, half = false, ...data }: { facts: Fact[]; half?: boolean } & { [key: `data-${string}`]: string }) {
  return (
    <dl {...data} className={`mt-6 grid max-w-3xl grid-cols-2 gap-x-6 gap-y-4 ${half ? '' : 'sm:grid-cols-3'}`}>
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
function Stages({ last, night, half }: { last: SleepLast; night: SleepNight; half: boolean }) {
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
      <dl className={`mt-3 grid grid-cols-2 gap-x-6 gap-y-3 ${half ? '' : 'sm:grid-cols-4'}`}>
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

/** The one large number of a night, and how it stands next to the usual one. */
export function Large({ value, compared, usually, children, ...data }: {
  value: string; compared: string | null; usually: string | null; children: ReactNode
} & { [key: `data-${string}`]: string | number }) {
  return (
    <>
      <p {...data} className="mt-2 text-4xl/10 font-semibold tracking-tight text-zinc-950 tabular-nums dark:text-white">{value}</p>
      <Text className="mt-1">
        {children}{compared !== null && <>, <span className="text-zinc-950 dark:text-white" data-compared="large">{compared}</span> ({usually})</>}
      </Text>
    </>
  )
}

/** Everything the mat says of a night, under its heading. `from`: "From 23:15 to 06:50", as a sentence of its own. */
export function MatNumbers({ last, night, from, half = false }: { last: SleepLast; night: SleepNight; from: boolean; half?: boolean }) {
  const { day, usual } = last
  const more = moreFacts(last, night)
  const none = noUsualText(usual)
  return (
    <>
      <Large value={hours(night.asleep_s)} compared={comparedText('length', night.asleep_s, usual.asleep_s)}
        usually={usuallyText('length', usual.asleep_s)} data-asleep={night.asleep_s}>Asleep</Large>
      <Text>{from ? 'From ' : ''}{fromTo(night)}</Text>
      {night.parts > 1 && <Text data-parts={night.parts}>In {night.parts} parts: the time up in between counts as awake.</Text>}
      {day.naps.map((nap) => <Text key={nap.start} data-nap="">{besideText(nap)}, not counted in the night</Text>)}
      <Stages last={last} night={night} half={half} />
      <Facts facts={mainFacts(last, night)} half={half} data-facts="main" />
      {none !== null && <Text className="mt-4" data-no-usual="">{none}</Text>}
      {more.length > 0 && <Fold title="More numbers" className="mt-4" data-more-numbers=""><Facts facts={more} half={half} data-facts="more" /></Fold>}
    </>
  )
}
