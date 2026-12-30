// The records page's section "Milestones": what the training adds up to. For all sports together and for each sport
// (or the one chosen): the last round number reached, with its day as a link to the workout that reached it, and the
// next one; the Eddington number with a sentence that says what it is; the best month and year next to this month and
// this year. Every earlier step is folded shut. A sport with few workouts is one line (`shownOf`). The numbers are the
// server's, the words `src/milestones.ts`'s.
import type { ReactNode } from 'react'
import type { Milestones } from '../api/records'
import { Fold } from '../blocks/fold'
import { Subheading } from '../catalyst/heading'
import { Link } from '../catalyst/link'
import { Text } from '../catalyst/text'
import { formatDay } from '../format/units'
import {
  MEASURES, bestText, eddingtonText, goalText, milestonesOf, nextText, shownOf,
  type MilestoneLadder, type MilestoneMeasure, type MilestoneStep, type SportMilestones,
} from '../milestones'
import { SPORTS, type Sport } from '../sport'

function StepDay({ step }: { step: MilestoneStep }) {
  return (
    <Link href={`/workouts/${step.workout_id}`} data-milestone-workout={step.workout_id}
      className="whitespace-nowrap text-zinc-950 underline decoration-zinc-950/30 hover:decoration-zinc-950 dark:text-white dark:decoration-white/30">
      {formatDay(step.day)}
    </Link>
  )
}

/** A name, its number, and what there is to say about it: one row, the name in a narrower column on a phone. */
function Row({ name, value, children, ...data }: { name: string; value: string; children: ReactNode } & { [key: `data-${string}`]: string | number }) {
  return (
    <div {...data} className="grid grid-cols-[6rem_1fr] gap-x-3 py-2 text-sm/6 sm:grid-cols-[11rem_1fr] sm:gap-x-6">
      <dt className="font-medium text-zinc-950 dark:text-white">{name}</dt>
      <dd className="flex flex-wrap gap-x-3 text-zinc-600 dark:text-zinc-400">
        <span className="font-semibold text-zinc-950 tabular-nums dark:text-white">{value}</span>
        {children}
      </dd>
    </div>
  )
}

function LadderRow({ ladder }: { ladder: MilestoneLadder }) {
  const last = ladder.steps[ladder.steps.length - 1]
  const next = nextText(ladder)
  return (
    <Row name={MEASURES[ladder.measure]} value={goalText(ladder.measure, last.goal, last.name)} data-milestone={ladder.measure} data-milestone-goal={last.goal}>
      <StepDay step={last} />
      {next !== null && <span className="tabular-nums" data-milestone-next="">{next}</span>}
    </Row>
  )
}

/** The steps before the last one of each measure, newest first, a column each. */
function Earlier({ ladders }: { ladders: MilestoneLadder[] }) {
  const lists = ladders.map(({ measure, steps }): [MilestoneMeasure, MilestoneStep[]] => [measure, steps.slice(0, -1).reverse()])
    .filter(([, steps]) => steps.length > 0)
  if (lists.length === 0) return null
  const count = lists.reduce((sum, [, steps]) => sum + steps.length, 0)
  return (
    <Fold title={`${count} earlier ${count === 1 ? 'step' : 'steps'}`} className="mt-1" data-milestones-earlier={String(count)}>
      <div className="mt-2 flex flex-wrap gap-x-12 gap-y-4 pl-5 text-sm/6">
        {lists.map(([measure, steps]) => (
          <div key={measure} className="max-sm:w-full">
            <p className="font-medium text-zinc-950 dark:text-white">{MEASURES[measure]}</p>
            <ul className="text-zinc-600 dark:text-zinc-400">
              {steps.map((step) => (
                <li key={step.goal} data-milestone-earlier={step.goal} className="flex flex-wrap gap-x-3">
                  <span className="min-w-20 tabular-nums">{goalText(measure, step.goal, step.name)}</span>
                  <StepDay step={step} />
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
    </Fold>
  )
}

function SportPart({ found, titled }: { found: SportMilestones; titled: boolean }) {
  const { ladders, waiting, eddington, best } = shownOf(found)
  const label = found.sport === null ? 'All sports' : SPORTS[found.sport].label
  return (
    <section className="mt-5" aria-label={`${label} milestones`} data-milestones-of={found.sport ?? 'all'}>
      {titled && <h3 className="text-sm/6 font-semibold text-zinc-950 dark:text-white">{label}</h3>}
      {waiting !== null && (
        <Text data-milestones-waiting="">
          {waiting.total} {waiting.total === 1 ? 'workout' : 'workouts'} so far
          {waiting.next !== null && `; the first step is ${goalText('workouts', waiting.next.goal, waiting.next.name)}`}.
        </Text>
      )}
      {ladders.length > 0 && (
        <dl className="mt-1 divide-y divide-zinc-950/5 dark:divide-white/5">
          {ladders.map((ladder) => <LadderRow key={ladder.measure} ladder={ladder} />)}
          {eddington !== null && (
            <Row name="Eddington number" value={String(eddington.number)} data-eddington={eddington.number}>
              <span className="min-w-0 flex-1 basis-60 tabular-nums">{eddingtonText(eddington)}</span>
            </Row>
          )}
          {best !== null && (['month', 'year'] as const).map((period) => {
            const text = bestText(best, period)
            return (
              <Row key={period} name={`Best ${period}`} value={text.value} data-best={period}>
                <span>{text.when}</span>
                <span className="tabular-nums">{text.now}</span>
              </Row>
            )
          })}
        </dl>
      )}
      <Earlier ladders={ladders} />
    </section>
  )
}

export function MilestonesSection({ found, sport }: { found: Milestones; sport: Sport | null }) {
  const listed = milestonesOf(found.sports, sport)
  if (listed.length === 0) return null // a sport without workouts has nothing to say here
  return (
    <section className="mt-10" aria-labelledby="milestones-heading" data-milestones={sport ?? 'all'}>
      <Subheading id="milestones-heading">Milestones{sport !== null && `, ${SPORTS[sport].label.toLowerCase()}`}</Subheading>
      {listed.map((one) => <SportPart key={one.sport ?? 'all'} found={one} titled={sport === null} />)}
    </section>
  )
}
