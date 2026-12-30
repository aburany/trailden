// The page "Weight" (session 1.9): the last weight and its day, how much the smoothed weight changed over four weeks and
// a year, a chart of the days (3 months, a year, all: the address says which), and the weights he typed in, each to
// correct or remove. It works without Withings; Settings has the connection. More and less, never good or bad: no goal,
// no advice, no colour that judges.
import { ScaleIcon } from '@heroicons/react/20/solid'
import { Suspense, useEffect, useMemo, useState, type FormEvent } from 'react'
import { useSearchParams } from 'react-router'
import { ApiError, holdReloads } from '../api/client'
import { useTypedWeight, useWeight, type Weight as WeightData } from '../api/weight'
import { ButtonGroup } from '../blocks/button-group'
import { EmptyState } from '../blocks/empty-state'
import { HowItWorks } from '../blocks/fold'
import { Alert, AlertActions, AlertDescription, AlertTitle } from '../catalyst/alert'
import { Button } from '../catalyst/button'
import { Dialog, DialogActions, DialogBody, DialogDescription, DialogTitle } from '../catalyst/dialog'
import { ErrorMessage, Field, FieldGroup, Label } from '../catalyst/fieldset'
import { Heading, Subheading } from '../catalyst/heading'
import { Input } from '../catalyst/input'
import { Link } from '../catalyst/link'
import { Text, TextLink } from '../catalyst/text'
import { WEIGHT_COLOURS } from '../chart/colours'
import { formatDay, type Day } from '../format/units'
import { lazyPage } from '../lazyPage'
import { Problem, RefreshProblem, SaveProblem } from './Problem'
import { RANGES, REFUSED, changeText, kilograms, rangeKey, shown, sinceText, typedKilograms } from './weightText'

const WeightChart = lazyPage(() => import('../chart/WeightChart'))
const TYPED_SHOWN = 5

/** Type one in, or correct one (`day` given: the day stays as it is). */
function WeightForm({ page, day: given, onClose }: { page: WeightData; day: Day | null; onClose: () => void }) {
  const save = useTypedWeight()
  const stored = given === null ? undefined : page.kilograms[page.days.indexOf(given)]
  const [text, setText] = useState(stored === undefined ? '' : String(stored))
  const [day, setDay] = useState<Day>(given ?? page.today)
  const [checked, setChecked] = useState(false)
  useEffect(() => holdReloads(), [])

  const value = typedKilograms(text)
  const refused = save.error instanceof ApiError && save.error.code in REFUSED ? save.error : null
  const wrongWeight = refused?.code === 'value_out_of_range' || (checked && typeof value !== 'number')
  const wrongDay = refused?.code === 'day_refused' || (checked && day === '')
  const replaces = given === null && page.typed.includes(day)

  const submit = (event: FormEvent) => {
    event.preventDefault()
    setChecked(true)
    save.reset()
    if (typeof value !== 'number' || day === '') return
    save.mutate({ kind: 'type', day, kilograms: value }, { onSuccess: onClose })
  }
  return (
    <Dialog open onClose={onClose}>
      <form onSubmit={submit} noValidate data-form="weight">
        <DialogTitle>{given === null ? 'Type in a weight' : `Correct ${formatDay(given)}`}</DialogTitle>
        <DialogDescription>What you type in counts for its day, also when your scale has another weight for it.</DialogDescription>
        <DialogBody>
          <FieldGroup>
            <Field>
              <Label>Weight (kg)</Label>
              <Input name="kilograms" value={text} autoComplete="off" inputMode="decimal" maxLength={8} autoFocus placeholder="such as 70.5"
                invalid={wrongWeight} onChange={(event) => { setText(event.target.value); if (save.isError) save.reset() }} />
              {wrongWeight && (
                <ErrorMessage data-refused="kilograms">{refused === null ? 'A number, such as 70.5.' : REFUSED.value_out_of_range}</ErrorMessage>
              )}
            </Field>
            {given === null && (
              <Field>
                <Label>Day</Label>
                <Input type="date" name="day" value={day} max={page.today} invalid={wrongDay}
                  onChange={(event) => { setDay(event.target.value); if (save.isError) save.reset() }} />
                {wrongDay && <ErrorMessage data-refused="day">{refused === null ? 'Choose a day.' : REFUSED.day_refused}</ErrorMessage>}
              </Field>
            )}
          </FieldGroup>
          {replaces && <Text className="mt-6" data-replaces="">You typed one in for this day before: this one takes its place.</Text>}
          {save.isError && refused === null && <div className="mt-6"><SaveProblem error={save.error} /></div>}
        </DialogBody>
        <DialogActions>
          <Button plain onClick={onClose}>Cancel</Button>
          <Button type="submit" disabled={save.isPending} data-weight-save="">Save</Button>
        </DialogActions>
      </form>
    </Dialog>
  )
}

function RemoveAlert({ page, day, onClose }: { page: WeightData; day: Day; onClose: () => void }) {
  const change = useTypedWeight()
  const what = change.error instanceof ApiError ? REFUSED[change.error.code] ?? null : null
  return (
    <Alert open onClose={onClose}>
      <AlertTitle>Remove {kilograms(page.kilograms[page.days.indexOf(day)])}?</AlertTitle>
      <AlertDescription>Typed in for {formatDay(day)}. If your scale has a weight for that day, it counts again.</AlertDescription>
      {change.isError && <div className="mt-4"><SaveProblem error={change.error} what={what} shows="the list behind this window shows" /></div>}
      <AlertActions>
        <Button plain onClick={onClose}>Cancel</Button>
        <Button color="red" disabled={change.isPending} data-remove-confirm=""
          onClick={() => change.mutate({ kind: 'remove', day }, { onSuccess: onClose })}>
          Remove
        </Button>
      </AlertActions>
    </Alert>
  )
}

function Typed({ page, onCorrect, onRemove }: { page: WeightData; onCorrect: (day: Day) => void; onRemove: (day: Day) => void }) {
  const [all, setAll] = useState(false)
  const newest = [...page.typed].reverse()
  const listed = all ? newest : newest.slice(0, TYPED_SHOWN)
  return (
    <section className="mt-12 max-w-xl" aria-labelledby="typed-heading">
      <Subheading id="typed-heading">Typed in by you</Subheading>
      <ul className="mt-2 divide-y divide-zinc-950/5 dark:divide-white/5" data-typed={page.typed.length}>
        {listed.map((day) => {
          const weight = kilograms(page.kilograms[page.days.indexOf(day)])
          return (
            <li key={day} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 py-2" data-typed-day={day}>
              <span className="text-sm/6 text-zinc-700 tabular-nums dark:text-zinc-300">
                <span className="font-medium text-zinc-950 dark:text-white">{weight}</span> {formatDay(day)}
              </span>
              <span className="flex gap-x-2">
                <Button outline onClick={() => onCorrect(day)} aria-label={`Correct ${weight}, ${formatDay(day)}`} data-correct={day}>Correct</Button>
                <Button outline onClick={() => onRemove(day)} aria-label={`Remove ${weight}, ${formatDay(day)}`} data-remove={day}>Remove</Button>
              </span>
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

function Legend() {
  return (
    <ul className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-sm/6 text-zinc-600 dark:text-zinc-400">
      <li className="flex items-center gap-x-2">
        <svg aria-hidden="true" viewBox="0 0 24 6" className="h-1.5 w-6 flex-none"><circle cx="12" cy="3" r="3" fill={WEIGHT_COLOURS.day} /></svg>
        One day
      </li>
      <li className="flex items-center gap-x-2">
        <svg aria-hidden="true" viewBox="0 0 24 6" className="h-1.5 w-6 flex-none"><line x1="0" y1="3" x2="24" y2="3" stroke={WEIGHT_COLOURS.smoothed} strokeWidth="2.5" /></svg>
        Smoothed
      </li>
    </ul>
  )
}

export default function Weight() {
  const [params] = useSearchParams()
  const range = rangeKey(params.get('range'))
  const weight = useWeight()
  const page = weight.data
  const drawn = useMemo(() => (page === undefined ? null : shown(page, range)), [page, range])
  const [form, setForm] = useState<{ day: Day | null } | null>(null)
  const [removing, setRemoving] = useState<Day | null>(null)

  if (page === undefined || drawn === null) {
    return (
      <>
        <Heading>Weight</Heading>
        <div className="mt-8">
          {weight.isError ? <Problem error={weight.error} retry={() => void weight.refetch()} /> : <Text>Loading…</Text>}
        </div>
      </>
    )
  }
  const lastDay = page.days.at(-1)
  return (
    <div data-weight-page={range}>
      <RefreshProblem query={weight} />
      <div className="flex flex-wrap items-center justify-between gap-4">
        <Heading>Weight</Heading>
        <Button onClick={() => setForm({ day: null })} data-type-weight="">Type in a weight</Button>
      </div>

      {page.unreadable > 0 && (
        <p role="status" data-weight-unreadable={page.unreadable}
          className="mt-6 max-w-xl rounded-lg bg-amber-50 px-4 py-3 text-sm/6 text-amber-900 ring-1 ring-amber-600/20 dark:bg-amber-400/10 dark:text-amber-200 dark:ring-amber-400/20">
          {page.unreadable === 1 ? '1 weight' : `${page.unreadable} weights`} of your scale can’t be read, so {page.unreadable === 1 ? 'it isn’t' : 'they aren’t'} shown
          here. <Link href="/settings" className="font-medium underline">The settings</Link> say what to do.
        </p>
      )}
      {lastDay === undefined ? (
        <EmptyState icon={ScaleIcon} title="No weight yet" className="mt-10" data-empty="weight">
          Type one in, or <TextLink href="/settings">connect your Withings scale</TextLink> in the settings.
        </EmptyState>
      ) : (
        <>
          <p className="mt-6 text-4xl/10 font-semibold tracking-tight text-zinc-950 tabular-nums dark:text-white" data-last={lastDay}>
            {kilograms(page.kilograms[page.kilograms.length - 1])}
          </p>
          <Text className="mt-1">
            {formatDay(lastDay)}{lastDay === page.today && ', today'}{page.typed.includes(lastDay) && ', typed in'}
          </Text>
          <dl className="mt-6 grid max-w-xl gap-x-8 gap-y-3 sm:grid-cols-2">
            {([['four-weeks', 'Over four weeks', page.four_weeks], ['a-year', 'Over a year', page.a_year]] as const).map(([key, name, change]) => (
              <div key={key} data-change={key}>
                <dt className="text-sm/6 text-zinc-500 dark:text-zinc-400">{name}</dt>
                <dd className="text-base/7 font-medium text-zinc-950 tabular-nums sm:text-sm/6 dark:text-white">{changeText(change)}</dd>
                {change !== null && <dd className="text-sm/6 text-zinc-500 tabular-nums dark:text-zinc-400">{sinceText(change)}</dd>}
              </div>
            ))}
          </dl>

          <div className="mt-8">
            <ButtonGroup label="The days shown" chosen={range} data-ranges=""
              choices={RANGES.map((option) => ({ key: option.key, label: option.label, href: `/weight?range=${option.key}` }))} />
          </div>
          {drawn.days.length === 0 ? (
            <EmptyState icon={ScaleIcon} title="No weight in these days" className="mt-10" data-empty="range">Choose a longer range.</EmptyState>
          ) : (
            <section className="mt-6" aria-label="The chart">
              <Suspense fallback={<div className="h-72 w-full rounded-lg bg-zinc-50 sm:h-80 dark:bg-white/5" data-chart="loading" />}>
                <WeightChart data={drawn} />
              </Suspense>
              <Legend />
            </section>
          )}
          <HowItWorks className="mt-4">
            <p>A smoothed weight is the average of the weights of that day and the six days before it. The line stops where more
              than two weeks have no weight.</p>
            <p>The two changes compare smoothed weights, up to your last one, so they can differ from the weights you see.</p>
            <p>Of several weigh-ins a day the first counts; one you typed in counts before your scale&apos;s.</p>
          </HowItWorks>
        </>
      )}
      {page.typed.length > 0 && <Typed page={page} onCorrect={(day) => setForm({ day })} onRemove={setRemoving} />}
      {form !== null && <WeightForm page={page} day={form.day} onClose={() => setForm(null)} />}
      {removing !== null && page.typed.includes(removing) && <RemoveAlert page={page} day={removing} onClose={() => setRemoving(null)} />}
    </div>
  )
}
