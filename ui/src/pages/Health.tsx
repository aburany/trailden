// The page "Health": two numbers that are never added up (the heart health score, which looks at a year, and Fitness,
// which looks at weeks), the eight parts of the score with what each comes from, and the values he typed in. The server
// works everything out; the recipe is in "How this works". Points next to each part, never good or bad: one colour for
// every bar, no advice, no goal, and no total while a part is missing.
import { useState } from 'react'
import { ApiError } from '../api/client'
import { useHealth, useHealthChange, type Health as HealthData, type HealthEntry, type HealthKind } from '../api/health'
import { HowItWorks } from '../blocks/fold'
import { Alert, AlertActions, AlertDescription, AlertTitle } from '../catalyst/alert'
import { Button } from '../catalyst/button'
import { Heading, Subheading } from '../catalyst/heading'
import { Link } from '../catalyst/link'
import { Text, TextLink } from '../catalyst/text'
import { formatDay, pointsOne } from '../format/units'
import { HealthForm } from './HealthForm'
import {
  KIND_NAMES, PART_NAMES, PROBLEMS, besides, buttonText, entryText, fitnessChange, fitnessNotes, partsText, pointsOf, pointsText, rowOf, unbroken, unreadableText,
  yearAgoPoints, yearAgoText, type PartKey,
} from './healthText'
import { Problem, RefreshProblem, SaveProblem } from './Problem'

const PARTS = Object.keys(PART_NAMES) as PartKey[]
const TYPED_SHOWN = 6
const AMBER = 'max-w-2xl rounded-lg bg-amber-50 px-4 py-3 text-sm/6 text-amber-900 ring-1 ring-amber-600/20 dark:bg-amber-400/10 dark:text-amber-200 dark:ring-amber-400/20'
const QUIET = 'text-sm/6 text-zinc-500 dark:text-zinc-400'
const BIG = 'mt-1 text-4xl/10 font-semibold tracking-tight text-zinc-950 tabular-nums dark:text-white'

/** What a part's button types in: nothing for what the app measures itself. */
function kindOf(key: PartKey): HealthKind | null {
  return key === 'activity' || key === 'sleep' ? null : key === 'weight' ? 'height' : key
}

function TwoNumbers({ page }: { page: HealthData }) {
  const { now, year_ago: before, fitness } = page
  const change = fitnessChange(fitness)
  const then = yearAgoText(before)
  return (
    <div className="mt-6 grid gap-x-12 gap-y-8 sm:grid-cols-2">
      <section aria-labelledby="score-heading" data-score={now.total ?? ''} data-parts={now.parts_there}>
        <Subheading id="score-heading">Heart health score</Subheading>
        {now.total === null ? (
          <p className="mt-1 text-base/7 text-zinc-950 dark:text-white" data-no-total="">{partsText(now.parts_there)}</p>
        ) : (
          <p className={BIG}>{now.total} <span className="text-base/7 font-normal tracking-normal text-zinc-500 dark:text-zinc-400">of 100</span></p>
        )}
        {then !== null && <p className={`mt-1 ${QUIET}`} data-year-ago={before.total ?? ''}>{then}</p>}
      </section>
      <section aria-labelledby="fitness-heading" data-health-fitness={fitness.today === null ? '' : pointsOne(fitness.today)}>
        <Subheading id="fitness-heading"><Link href="/fitness" className="underline decoration-zinc-950/30 underline-offset-2 dark:decoration-white/30">Fitness</Link></Subheading>
        {fitness.today !== null && <p className={BIG}>{pointsOne(fitness.today)}</p>}
        {change !== null && <p className={`mt-1 tabular-nums ${QUIET}`} data-fitness-change="">{change}</p>}
        {fitnessNotes(fitness).map((note) => <p key={note} className={`mt-1 ${QUIET}`} data-fitness-note="">{note}</p>)}
      </section>
    </div>
  )
}

function Part({ name, page, onType }: { name: PartKey; page: HealthData; onType: (kind: HealthKind) => void }) {
  const { value, lines, asks } = rowOf(name, page)
  const points = pointsOf(name, page.now)
  const then = yearAgoPoints(name, page.year_ago)
  const kind = kindOf(name)
  const typed = kind !== null && page.entries.some((entry) => entry.kind === kind)
  return (
    <li className="grid gap-x-8 gap-y-3 py-5 sm:grid-cols-[minmax(0,1fr)_14rem]" data-part={name} data-points={points ?? ''}>
      <div className="min-w-0">
        <h3 className="text-sm/6 font-medium text-zinc-500 dark:text-zinc-400">{PART_NAMES[name]}</h3>
        {value !== null && <p className="text-base/7 font-medium text-zinc-950 tabular-nums dark:text-white" data-value="">{unbroken(value)}</p>}
        {lines.map((line) => <p key={line} className={`tabular-nums ${QUIET}`} data-line="">{unbroken(line)}</p>)}
        {asks.map((ask) => <p key={ask} className="text-sm/6 text-zinc-950 dark:text-white" data-ask="">{ask}</p>)}
      </div>
      <div>
        <p className="text-sm/6 font-medium text-zinc-950 tabular-nums dark:text-white">{pointsText(points)}</p>
        <div aria-hidden="true" className="mt-1 h-2 overflow-hidden rounded-full bg-zinc-950/5 dark:bg-white/10">
          <div className="h-full rounded-full bg-zinc-500 dark:bg-zinc-400" style={{ width: `${points ?? 0}%` }} data-bar={points ?? 0} />
        </div>
        {then !== null && <p className={`mt-1 tabular-nums ${QUIET}`} data-part-year-ago="">{then}</p>}
      </div>
      {kind !== null && page.can_store && (
        <div>
          <Button outline onClick={() => onType(kind)} data-type={kind} aria-label={`${buttonText(kind, typed)}: ${KIND_NAMES[kind]}`}>
            {buttonText(kind, typed)}
          </Button>
        </div>
      )}
    </li>
  )
}

function RemoveAlert({ entry, onClose }: { entry: HealthEntry; onClose: () => void }) {
  const change = useHealthChange()
  const what = change.error instanceof ApiError ? PROBLEMS[change.error.code] ?? null : null
  return (
    <Alert open onClose={onClose}>
      <AlertTitle>Remove {KIND_NAMES[entry.kind].toLowerCase()} of {formatDay(entry.day)}?</AlertTitle>
      <AlertDescription>It can’t be brought back. If there is an older one, that one counts again.</AlertDescription>
      {change.isError && <div className="mt-4"><SaveProblem error={change.error} what={what} shows="the list behind this window shows" /></div>}
      <AlertActions>
        <Button plain onClick={onClose}>Cancel</Button>
        <Button color="red" disabled={change.isPending} data-remove-confirm=""
          onClick={() => change.mutate({ kind: 'remove', id: entry.id }, { onSuccess: onClose })}>
          Remove
        </Button>
      </AlertActions>
    </Alert>
  )
}

/** Without a key nothing can be removed here: with the key back, the values are too. */
function Typed({ entries, canRemove, onRemove }: { entries: HealthEntry[]; canRemove: boolean; onRemove: (entry: HealthEntry) => void }) {
  const [all, setAll] = useState(false)
  const newest = [...entries].reverse()
  const listed = all ? newest : newest.slice(0, TYPED_SHOWN)
  return (
    <section className="mt-12 max-w-2xl" aria-labelledby="typed-heading">
      <Subheading id="typed-heading">Typed in by you</Subheading>
      <Text className="mt-1">The newest of each counts. An older one stays, for the numbers of a year ago. Of the height, the newest one counts for every day.</Text>
      <ul className="mt-2 divide-y divide-zinc-950/5 dark:divide-white/5" data-typed={entries.length}>
        {listed.map((entry) => {
          const more = besides(entry)
          return (
            <li key={entry.id} className="flex items-center justify-between gap-x-4 py-2" data-typed-kind={entry.kind}>
              <span className="text-sm/6 text-zinc-700 tabular-nums dark:text-zinc-300">
                <span className="font-medium text-zinc-950 dark:text-white">{KIND_NAMES[entry.kind]}</span>{' '}
                {unbroken(entryText(entry) ?? 'can’t be read')}{more !== null && `, ${more}`}, {formatDay(entry.day)}
              </span>
              {canRemove && (
                <Button outline onClick={() => onRemove(entry)} aria-label={`Remove ${KIND_NAMES[entry.kind].toLowerCase()}, ${formatDay(entry.day)}`} data-remove="">Remove</Button>
              )}
            </li>
          )
        })}
      </ul>
      {listed.length < newest.length && (
        <Button outline className="mt-3" onClick={() => setAll(true)} data-show-typed="">Show all {newest.length}</Button>
      )}
    </section>
  )
}

function Recipe() {
  return (
    <HowItWorks className="mt-6">
      <p>The score is the plain average of eight parts, each from 0 to 100 points. The recipe is “Life’s Essential 8” of the
        American Heart Association, for adults. This page isn’t theirs, and they haven’t checked it.</p>
      <p>In 46 studies put together, fewer people with high scores died during the study than people with low ones. That shows a
        link. It doesn’t prove that raising your score changes anything for you.</p>
      <p><b className="font-medium text-zinc-950 dark:text-white">What the score can’t do.</b> It is no diagnosis. It doesn’t reward training more: activity has
        all its points at 150 minutes a week. It moves slowly: most parts change once or twice a year. It counts muscle like fat,
        because it only looks at weight and height.</p>
      <p><b className="font-medium text-zinc-950 dark:text-white">Fitness</b> is the number of the page Fitness: what you trained in the last weeks. It is never added to
        the score, because the two say different things.</p>
      <p><b className="font-medium text-zinc-950 dark:text-white">Activity:</b> 150 minutes a week give 100, 120 give 90, 90 give 80, 60 give 60, 30 give 40, and 1 gives 20.
        Every workout counts except one you marked “Not training”. A week the app can’t know is left out, never counted as no training.</p>
      <p><b className="font-medium text-zinc-950 dark:text-white">Sleep:</b> 7 to 9 hours asleep give 100, 9 to 10 give 90, 6 to 7 give 70, 5 to 6 or 10 and more give 40,
        4 to 5 give 20, less gives 0.</p>
      <p><b className="font-medium text-zinc-950 dark:text-white">Weight for your height (BMI):</b> under 25 gives 100, under 30 gives 70, under 35 gives 30, under 40 gives
        15, more gives 0.</p>
      <p><b className="font-medium text-zinc-950 dark:text-white">Blood pressure:</b> under 120 and under 80 give 100; 120 to 129 and under 80 give 75; 130 to 139 or 80 to
        89 give 50; 140 to 159 or 90 to 99 give 25; more gives 0. The worse of the two numbers decides. With medicine for it, 20
        points less.</p>
      <p><b className="font-medium text-zinc-950 dark:text-white">Cholesterol (non-HDL):</b> under 130&nbsp;mg/dl gives 100, under 160 gives 60, under 190 gives 40, under 220
        gives 20, more gives 0. In mmol/l: up to 3.36, 4.13, 4.91 and 5.68. With medicine for it, 20 points less.</p>
      <p><b className="font-medium text-zinc-950 dark:text-white">Blood sugar (HbA1c):</b> under 5.7 % gives 100, under 6.5 % gives 60. With diabetes, or from 6.5 % on: under
        7 % gives 40, under 8 % gives 30, under 9 % gives 20, under 10 % gives 10, more gives 0. In mmol/mol: under 39, 48, 53, 64, 75 and 86.</p>
      <p><b className="font-medium text-zinc-950 dark:text-white">Smoking:</b> never gives 100, stopped 5 years ago or more gives 75, 1 to 5 years ago gives 50, under a year
        ago gives 25, and so does vaping; smoking gives 0. If somebody smokes indoors at home, 20 points less.</p>
      <p><b className="font-medium text-zinc-950 dark:text-white">Food:</b> 15 or 16 of the 16 questions give 100, 12 to 14 give 80, 8 to 11 give 50, 4 to 7 give 25, fewer
        give 0.</p>
      <p>What you type in counts for two years, and after one the page asks for a new one. Your height counts always. What you type in is
        stored encrypted, and the key is on your server only. Keep a copy of the key: without it these values can’t be read
        (“Keep a copy of the key” in the app’s operations guide).</p>
    </HowItWorks>
  )
}

export default function Health() {
  const health = useHealth()
  const page = health.data
  const [form, setForm] = useState<HealthKind | null>(null)
  const [removing, setRemoving] = useState<HealthEntry | null>(null)

  if (page === undefined) {
    return (
      <>
        <Heading>Health</Heading>
        <div className="mt-8">
          {health.isError ? <Problem error={health.error} retry={() => void health.refetch()} /> : <Text>Loading…</Text>}
        </div>
      </>
    )
  }
  const unreadable = page.can_store ? unreadableText(page.entries) : null
  return (
    <div data-health-page="">
      <RefreshProblem query={health} />
      <Heading>Health</Heading>
      {!page.can_store && (
        <p role="status" data-no-key="" className={`mt-6 ${AMBER}`}>
          The server has no encryption key. What you type in here is only ever stored encrypted, so nothing can be typed in
          {page.entries.length > 0 && ', and what you typed in before can’t be read'} until it has one. “Lost or changed key” in the app’s
          operations guide says what to do.
        </p>
      )}
      {unreadable !== null && (
        <p role="status" data-health-unreadable="" className={`mt-6 ${AMBER}`}>
          {unreadable}
        </p>
      )}
      <TwoNumbers page={page} />
      <Recipe />
      <ul className="mt-8 max-w-4xl divide-y divide-zinc-950/5 border-y border-zinc-950/5 dark:divide-white/5 dark:border-white/5" aria-label="The eight parts">
        {PARTS.map((name) => <Part key={name} name={name} page={page} onType={setForm} />)}
      </ul>
      {page.now.weight.state === 'no_weight' && (
        <Text className="mt-4">Weights are on the page <TextLink href="/weight">Weight</TextLink>.</Text>
      )}
      {page.entries.length > 0 && <Typed entries={page.entries} canRemove={page.can_store} onRemove={setRemoving} />}
      {form !== null && <HealthForm kind={form} page={page} onClose={() => setForm(null)} />}
      {removing !== null && page.entries.some((entry) => entry.id === removing.id) && <RemoveAlert entry={removing} onClose={() => setRemoving(null)} />}
    </div>
  )
}
