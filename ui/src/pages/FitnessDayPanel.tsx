// One day of the form chart explained (step 7c; GET fitness/day): every number of the day with what makes it.
// On a phone the workouts' table keeps two columns, the workout (its "days before" on a line of its own) and what it
// adds: its load and its weight show from the small breakpoint on (the browser check holds "Adds" on the screen).
// Fitness and fatigue: the workouts that make them, largest first, each a link to its page (by its sport and
// day), with what each adds; the ones too small to list are counted and summed, so the shares add up to the
// number. Form: the day before's fitness and fatigue it is made from. A sport's usual level: what it is made
// from. Words only for what the numbers are: no zone, no band, no word of risk (Ákos, 7c).
import { ChevronLeftIcon, ChevronRightIcon } from '@heroicons/react/20/solid'
import type { Contributions, FitnessDay } from '../api/fitness'
import { USUAL_WHY, sportOf, useFitnessDay, type FitnessScope } from '../api/fitness'
import { Stats, type Stat } from '../blocks/stats'
import { Badge } from '../catalyst/badge'
import { Button } from '../catalyst/button'
import { Subheading } from '../catalyst/heading'
import { Link } from '../catalyst/link'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '../catalyst/table'
import { Text } from '../catalyst/text'
import { formatDay, percent, pointsOne, type Day } from '../format/units'
import { SPORTS } from '../sport'
import { Problem } from './Problem'

const WEIGHT_WORDS = (weight: number) => (weight === 1 ? 'in full' : `at ${weight.toLocaleString('en-GB')}`)

function formText(found: FitnessDay, value: number | null | undefined): string {
  return found.form_unit === 'percent' ? percent(value) : pointsOne(value)
}

function numbers(found: FitnessDay): Stat[] {
  const stats: Stat[] = [
    { key: 'load', name: 'Load', value: pointsOne(found.load?.value) },
    { key: 'fitness', name: 'Fitness', value: pointsOne(found.fitness?.value) },
    { key: 'fatigue', name: 'Fatigue', value: pointsOne(found.fatigue?.value) },
    { key: 'form', name: 'Form', value: found.form?.value == null ? 'none' : formText(found, found.form.value) },
  ]
  if (found.usual !== null) {
    stats.push({ key: 'usual', name: 'Usual level of form', value: found.usual.value === null ? 'none' : percent(found.usual.value) })
  } else if (found.form_unit === 'points') {
    stats.push({ key: 'usual', name: 'Usual level of form', value: '0' })
  }
  return stats
}

/** The workouts that make a day's fitness or fatigue, largest first; the rest counted and summed. */
function Shares({ by, what }: { by: Contributions; what: 'fitness' | 'fatigue' }) {
  return (
    <div className="mt-3" data-share-list={what}>
      <Table dense className="[--gutter:--spacing(1)]">
        <TableHead>
          <TableRow>
            <TableHeader>Workout</TableHeader>
            <TableHeader className="text-right max-sm:hidden">Its load</TableHeader>
            <TableHeader className="max-sm:hidden">Counts</TableHeader>
            <TableHeader className="text-right">Adds</TableHeader>
          </TableRow>
        </TableHead>
        <TableBody>
          {by.workouts.map((share) => (
            <TableRow key={share.workout_id} data-share={share.workout_id}>
              <TableCell className="whitespace-normal">
                <Link href={`/workouts/${share.workout_id}`} className="font-medium text-zinc-950 underline decoration-zinc-950/30 hover:decoration-zinc-950 dark:text-white dark:decoration-white/30">
                  {SPORTS[share.sport].label}, {formatDay(share.day)}
                </Link>
                <span className="block text-zinc-500 sm:ml-2 sm:inline dark:text-zinc-400">
                  {share.days_ago === 0 ? 'that day' : share.days_ago === 1 ? 'the day before' : `${share.days_ago} days before`}
                </span>
              </TableCell>
              <TableCell className="text-right tabular-nums max-sm:hidden">{pointsOne(share.load_points)}</TableCell>
              <TableCell className="max-sm:hidden">{WEIGHT_WORDS(share.weight)}</TableCell>
              <TableCell className="text-right tabular-nums" data-share-adds="">{pointsOne(share.share)}</TableCell>
            </TableRow>
          ))}
          {by.others > 0 && (
            <TableRow data-share-others={by.others}>
              <TableCell className="whitespace-normal text-zinc-500 dark:text-zinc-400">
                {by.others} earlier or smaller {by.others === 1 ? 'workout' : 'workouts'}, together
              </TableCell>
              <TableCell className="max-sm:hidden" />
              <TableCell className="max-sm:hidden" />
              <TableCell className="text-right tabular-nums">{pointsOne(by.others_share)}</TableCell>
            </TableRow>
          )}
          {by.carried !== 0 && (
            <TableRow>
              <TableCell className="whitespace-normal text-zinc-500 dark:text-zinc-400">Carried from before the history</TableCell>
              <TableCell className="max-sm:hidden" />
              <TableCell className="max-sm:hidden" />
              <TableCell className="text-right tabular-nums">{pointsOne(by.carried)}</TableCell>
            </TableRow>
          )}
        </TableBody>
      </Table>
      <Text className="mt-2">
        Together: {pointsOne(by.value)}. A workout counts {what === 'fitness' ? 'for about six weeks' : 'for about a week'},
        less each day; another sport counts at its weight.
      </Text>
    </div>
  )
}

function Average({ found, what }: { found: FitnessDay; what: 'fitness' | 'fatigue' }) {
  const number = found[what]
  if (number === null) return null
  return (
    <section className="mt-8" aria-labelledby={`day-${what}`}>
      <Subheading id={`day-${what}`}>{what === 'fitness' ? 'Fitness' : 'Fatigue'}: {pointsOne(number.value)}</Subheading>
      {number.explain_en && <Text className="mt-1">{number.explain_en}</Text>}
      {number.by !== null && <Shares by={number.by} what={what} />}
    </section>
  )
}

function FormAndUsual({ found, sport }: { found: FitnessDay; sport: string | null }) {
  const form = found.form
  const usual = found.usual
  return (
    <section className="mt-8" aria-labelledby="day-form">
      <Subheading id="day-form">Form: {form?.value == null ? 'none' : formText(found, form.value)}</Subheading>
      {form?.explain_en && <Text className="mt-1">{form.explain_en}</Text>}
      {form !== null && form.value === null && (
        <Text className="mt-1">No form that day: {sport ?? 'the'} fitness is under 5, too little to give one.</Text>
      )}
      {found.form_unit === 'points' && (
        <Text className="mt-2">
          The classic number counts every sport in full on both sides, so its usual level is always 0: the dashed
          line at 0.
        </Text>
      )}
      {usual !== null && (
        <div className="mt-2" data-usual-value={usual.value === null ? '' : String(usual.value)}>
          {usual.value !== null && usual.fitness !== null && usual.slow_fatigue !== null ? (
            <Text>
              Usual level of form: {percent(usual.value)}. It is the form {sport ?? 'this sport'} would have if its
              fatigue were counted as slowly as its fitness: the same daily load, averaged over about six weeks
              instead of one ({pointsOne(usual.slow_fatigue)}), against the same fitness ({pointsOne(usual.fitness)}).
              In steady training that is where its form sits, because the other sports count more for its fatigue
              than for its fitness.
            </Text>
          ) : (
            <Text>No usual level of form that day: {USUAL_WHY[usual.reason ?? 'no_rows']}.</Text>
          )}
        </div>
      )}
    </section>
  )
}

export function FitnessDayPanel({ scope, day, onStep }: {
  scope: FitnessScope
  day: Day
  onStep: (by: -1 | 1) => void
}) {
  const answer = useFitnessDay(scope, day)
  const family = sportOf(scope)
  const sport = family === null ? null : SPORTS[family].label.toLowerCase()
  return (
    <section className="mt-10 border-t border-zinc-950/10 pt-8 dark:border-white/10" aria-labelledby="day-heading" data-fitness-day={day}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="day-heading" className="text-lg/7 font-semibold text-zinc-950 sm:text-base/7 dark:text-white">
          {formatDay(day)}
          {answer.data?.stored === false && <Badge color="zinc" className="ml-2 align-middle">a rest day, worked out</Badge>}
        </h2>
        <span className="flex gap-2">
          <Button plain onClick={() => onStep(-1)} data-day-step="-1" aria-label="The day before">
            <ChevronLeftIcon />
          </Button>
          <Button plain onClick={() => onStep(1)} data-day-step="1" aria-label="The day after">
            <ChevronRightIcon />
          </Button>
        </span>
      </div>
      {answer.isPending && <Text className="mt-4">Loading…</Text>}
      {answer.isError && <div className="mt-4"><Problem error={answer.error} retry={() => void answer.refetch()} /></div>}
      {answer.data !== undefined && answer.data.load === null && (
        <Text className="mt-4" data-day-empty="">No numbers on this day: it is before the first workout or after today.</Text>
      )}
      {answer.data !== undefined && answer.data.load !== null && (
        <div data-day-ready="">
          <Stats className="mt-4" stats={numbers(answer.data)} data-day-numbers="" />
          {[answer.data.fitness?.settled, answer.data.fatigue?.settled, answer.data.form?.settled].includes(false) && (
            <Text className="mt-2" data-day-building="">
              Still building up: the history behind these numbers is under 126 days, too short to trust them yet.
            </Text>
          )}
          <Average found={answer.data} what="fitness" />
          <Average found={answer.data} what="fatigue" />
          <FormAndUsual found={answer.data} sport={sport} />
        </div>
      )}
    </section>
  )
}
