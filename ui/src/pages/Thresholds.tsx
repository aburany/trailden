// The page "Thresholds": the values the load of every workout is worked out with. **A value changes only when the
// athlete types it or accepts it** (his rule: a check of the suggestions found wrong ones). So nothing is chosen
// beforehand, every suggestion has its own "Accept" and "Not now" with its reasons and warnings beside them, and
// there is no button for a whole list.
//
// - Suggestions: what his workouts of the last months say now (`thresholds/offers`, asked apart from the values).
// - The values: a card for each sport with what is in force today and where it came from, its history with a "Remove"
//   for a typing mistake, and "Change" (ThresholdForm.tsx). What each value means is folded at the card's end.
// - From your past workouts: what the app would have suggested over the years, oldest first.
//
// **What a press answers is said where the press was** (review B: on a phone the top of the page is screens away): in the
// list, or in the card of the sport for a value typed in or removed. The line gets the keyboard focus (`Answer`), so it
// is in view, is read aloud, and Tab goes on from there.
//
// **Little text** (his wish, 27 Dec): the first screen is for the suggestions and today's values. What explains the page is
// in "How this works"; what he needs before "Accept" stays with the suggestion: what it takes the place of, from when it
// counts, how many workouts change, the workouts it rests on and every warning.
//
// After a change the load, fitness and form are worked out again; the frame's notice says so, and every page's data
// is asked again when it is done (api/thresholds.ts).
import { ExclamationTriangleIcon } from '@heroicons/react/16/solid'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { ApiError } from '../api/client'
import { useMe } from '../api/me'
import {
  useThresholdChange, useThresholdOffers, useThresholds,
  type ThresholdKey, type ThresholdOffer, type ThresholdOfferList, type ThresholdOffers, type Thresholds, type ThresholdStored, type ThresholdValues,
} from '../api/thresholds'
import { Fold, HowItWorks } from '../blocks/fold'
import { Alert, AlertActions, AlertDescription, AlertTitle } from '../catalyst/alert'
import { Badge } from '../catalyst/badge'
import { Button } from '../catalyst/button'
import { Heading, Subheading } from '../catalyst/heading'
import { Link } from '../catalyst/link'
import { Text } from '../catalyst/text'
import { formatDay } from '../format/units'
import { SPORTS } from '../sport'
import { Problem, RefreshProblem, SaveProblem } from './Problem'
import { ThresholdForm } from './ThresholdForm'
import {
  GROUPS, KEYS, WARNINGS, basisText, changeProblemText, daysText, evidenceText, filesText, groupOf, hidesText, insteadText, longLabel, nothingText, replacedBy,
  reworksText, sinceText, sourceText, valueText,
  type Group,
} from './thresholdText'

const CARD = 'rounded-lg px-4 py-4 ring-1 ring-zinc-950/10 sm:px-6 dark:ring-white/10'
const SMALL = 'text-sm/6 text-zinc-500 dark:text-zinc-400'
const STEPS_SHOWN = 5

const BUSY = 'aria-disabled:opacity-50' // a button that waits is not `disabled`: that would drop the keyboard focus

/** What the last press answered, and where it is said: in one of the two lists, or in a card (its group's id). */
type Said = { where: string; text: string; press: number }

/** An answer to a press: brought into view, with the keyboard focus. `settled`: once what follows from the press is on
 * the page too (the list made again), it is brought into view once more, unless he has moved on meanwhile. */
function Answer({ settled, children, ...rest }: { settled: boolean; children: ReactNode; 'data-said'?: string; 'data-answer'?: string }) {
  const line = useRef<HTMLDivElement>(null)
  const shown = useRef(false)
  useEffect(() => {
    // In the next frame: a dialog that closes gives the focus back to its button first.
    const frame = requestAnimationFrame(() => {
      if (line.current === null || (shown.current && document.activeElement !== line.current)) return
      shown.current = true
      line.current.focus({ preventScroll: true })
      const { top, bottom } = line.current.getBoundingClientRect()
      // Out of sight or at the very edge: near the top, so that what follows it (the next one, the card) shows too.
      if (top < 40 || bottom > window.innerHeight - 120) line.current.scrollIntoView({ block: 'start' })
    })
    return () => cancelAnimationFrame(frame)
  }, [settled])
  return <div ref={line} tabIndex={-1} className="mt-4 scroll-mt-20 rounded-lg outline-hidden" {...rest}>{children}</div>
}

function SaidLine({ said, where, settled }: { said: Said | null; where: string; settled: boolean }) {
  if (said?.where !== where) return null
  return (
    <Answer key={said.press} settled={settled} data-said={where}>
      <p className="rounded-lg bg-green-50 px-4 py-3 text-sm/6 text-green-900 ring-1 ring-green-600/20 dark:bg-green-400/10 dark:text-green-200 dark:ring-green-400/20">
        {said.text}
      </p>
    </Answer>
  )
}

/** One stored value, with "Remove". */
function Entry({ id, entry, onRemove }: { id: ThresholdKey; entry: ThresholdStored; onRemove: () => void }) {
  return (
    <li className="flex items-center justify-between gap-x-4 py-1" data-entry={entry.id}>
      <span className="text-sm/6 text-zinc-700 tabular-nums dark:text-zinc-300">
        <span className="font-medium text-zinc-950 dark:text-white">{valueText(id, entry.value)}</span>
        {' '}{entry.back_dated ? `from your first workout, ${formatDay(entry.since)}` : sinceText(entry.since)}
        <span className="text-zinc-500 dark:text-zinc-400">
          {entry.accepted ? `, accepted (suggested ${formatDay(entry.made_on)})` : ', typed in'}
        </span>
      </span>
      <Button outline onClick={onRemove} data-remove={entry.id} aria-label={`Remove ${valueText(id, entry.value)} ${sinceText(entry.since)}`}>
        Remove
      </Button>
    </li>
  )
}

function Value({ found, onRemove }: { found: ThresholdValues; onRemove: (entry: ThresholdStored) => void }) {
  const { key, in_force: now, entries } = found
  return (
    <li className="py-3 first:pt-0 last:pb-0" data-threshold={key} data-source={now?.source ?? 'none'}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-4">
        <h3 className="text-base/7 font-medium text-zinc-950 sm:text-sm/6 dark:text-white">{KEYS[key].label}</h3>
        <span className={now === null ? SMALL : 'text-lg/7 font-semibold text-zinc-950 tabular-nums dark:text-white'} data-value="">
          {now === null ? 'Not set' : valueText(key, now.value)}
        </span>
      </div>
      <div className="flex flex-wrap gap-x-4">
        {now !== null && <p className="text-sm/6 text-zinc-700 dark:text-zinc-300" data-from="">{sourceText(now)}</p>}
        {entries.length > 0 && (
          <details className="open:w-full" data-history={key}>
            <summary className="cursor-pointer text-sm/6 text-zinc-700 underline decoration-zinc-950/20 dark:text-zinc-300 dark:decoration-white/20">
              {entries.length === 1 ? '1 value set' : `${entries.length} values set, oldest first`}
            </summary>
            <ul className="mt-1 divide-y divide-zinc-950/5 dark:divide-white/5">
              {entries.map((entry) => <Entry key={entry.id} id={key} entry={entry} onRemove={() => onRemove(entry)} />)}
            </ul>
          </details>
        )}
      </div>
    </li>
  )
}

/** What a card's values mean, and what the app does without them. */
function Meanings({ keys }: { keys: ThresholdKey[] }) {
  return (
    <Fold title={keys.length === 1 ? 'What this means' : 'What these mean'} className="mt-3" data-meanings="">
      <dl className={`mt-1 space-y-2 pl-5 ${SMALL}`}>
        {keys.map((key) => (
          <div key={key}>
            <dt className="font-medium text-zinc-700 dark:text-zinc-300">{KEYS[key].label}</dt>
            <dd>{KEYS[key].use}</dd>
          </div>
        ))}
      </dl>
    </Fold>
  )
}

function RemoveAlert({ id, entry, onClose, onDone }: { id: ThresholdKey; entry: ThresholdStored; onClose: () => void; onDone: () => void }) {
  const change = useThresholdChange()
  const changed = change.error instanceof ApiError && change.error.code === 'entry_changed' // it names a value of before
  return (
    <Alert open onClose={onClose}>
      <AlertTitle>Remove {valueText(id, entry.value)}?</AlertTitle>
      <AlertDescription>
        {longLabel(id)}, {sinceText(entry.since)}. The value before it, if there is one, counts again from then on, and
        the load, fitness and form are worked out again.
      </AlertDescription>
      {change.isError && <div className="mt-4"><SaveProblem error={change.error} what={changeProblemText(change.error)} shows="the list behind this window shows" /></div>}
      <AlertActions>
        <Button plain onClick={onClose}>Cancel</Button>
        <Button color="red" className={BUSY} disabled={changed} aria-disabled={change.isPending} data-remove-confirm=""
          onClick={() => { if (!change.isPending) change.mutate({ kind: 'remove', id: entry.id, value: entry.value }, { onSuccess: onDone }) }}>
          Remove
        </Button>
      </AlertActions>
    </Alert>
  )
}

/** The workouts a suggestion rests on. */
function Evidence({ offer }: { offer: ThresholdOffer }) {
  return (
    <ul className="flex flex-wrap gap-x-6 text-sm/6 text-zinc-700 tabular-nums dark:text-zinc-300">
      {offer.evidence.map((found) => {
        const name = `${SPORTS[found.sport].label}, ${formatDay(found.day)}`
        const number = evidenceText(found, offer.key)
        return (
          <li key={`${found.workout_id ?? ''} ${found.day} ${number}`}>
            {found.workout_id === null ? name : (
              <Link href={`/workouts/${found.workout_id}`} data-evidence={found.workout_id}
                className="underline decoration-zinc-950/30 hover:decoration-zinc-950 dark:decoration-white/30">{name}</Link>
            )}
            {number !== '' && <span className="text-zinc-500 dark:text-zinc-400">: {number}</span>}
          </li>
        )
      })}
    </ul>
  )
}

/** The days a suggested resting heart rate rests on: in one line, and each of them on request. */
function Days({ offer }: { offer: ThresholdOffer }) {
  return (
    <details className="mt-1" data-days={offer.days.length}>
      <summary className="cursor-pointer text-sm/6 text-zinc-700 tabular-nums underline decoration-zinc-950/20 dark:text-zinc-300 dark:decoration-white/20">
        {daysText(offer.days)}
      </summary>
      <ul className="mt-1 gap-x-8 text-sm/6 text-zinc-700 tabular-nums sm:columns-2 lg:columns-3 dark:text-zinc-300">
        {offer.days.map(({ day, bpm }) => (
          <li key={day}>{formatDay(day)}<span className="text-zinc-500 dark:text-zinc-400">: {Math.round(bpm)} bpm</span></li>
        ))}
      </ul>
    </details>
  )
}

function Offer({ offer, offers, values, replaces, hidesSteps, busy, onAccept, onDismiss, onType }: {
  offer: ThresholdOffer; offers: ThresholdOffers; values: ThresholdValues[]; replaces: ThresholdStored | null; hidesSteps: boolean; busy: boolean; onAccept: () => void; onDismiss: () => void; onType: () => void
}) {
  const { key, needs } = offer
  const reworks = reworksText(offer, values)
  return (
    <li className={CARD} data-offer={key} data-offer-made={offer.made_on}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h3 className="text-base/7 font-medium text-zinc-950 sm:text-sm/6 dark:text-white">{longLabel(key)}</h3>
        <Badge color={offer.confidence === 'high' ? 'green' : 'zinc'}>
          {offer.confidence === 'high' ? 'Well supported' : 'Less sure'}
        </Badge>
      </div>
      <p className="mt-1 text-sm/6 text-zinc-700 tabular-nums dark:text-zinc-300">
        <span className="text-lg/7 font-semibold text-zinc-950 dark:text-white" data-offer-value="">{valueText(key, offer.value)}</span>
        {' '}
        <span data-offer-old="">{insteadText(offer, values)}</span>
      </p>
      <p className="text-sm/6 text-zinc-700 dark:text-zinc-300">
        {offer.back_dated
          ? `Counts from your first workout, ${formatDay(offer.since)}, so for all your past ones.`
          : `Counts from ${formatDay(offer.since)}.`}
        {replaces !== null && (
          <span data-replaces=""> It takes the place of the {valueText(key, replaces.value)} you typed in for that day.</span>
        )}
      </p>
      {reworks !== null && <p className="text-sm/6 text-zinc-700 dark:text-zinc-300" data-reworks="">{reworks}</p>}
      {hidesSteps && (
        <p className="text-sm/6 text-zinc-700 dark:text-zinc-300" data-hides-steps="">
          {hidesText(key)}
        </p>
      )}
      <p className={`mt-2 ${SMALL}`}>It is {basisText(offer)}:</p>
      {offer.days.length > 0 ? <Days offer={offer} /> : <Evidence offer={offer} />}
      {offer.warnings.length > 0 && (
        <ul className="mt-3 space-y-1 text-sm/6 text-amber-800 dark:text-amber-300">
          {offer.warnings.map((warning) => (
            <li key={warning} className="flex gap-x-2" data-warning={warning}>
              <ExclamationTriangleIcon aria-hidden="true" className="mt-1 size-4 flex-none text-amber-500" />
              <span>{WARNINGS[warning]}</span>
            </li>
          ))}
        </ul>
      )}
      {needs !== null && !offer.warnings.includes('accept_with_max_hr') && (
        <p className="mt-3 text-sm/6 text-zinc-700 dark:text-zinc-300">It fits only under the max heart rate suggested in this list: the two are accepted together.</p>
      )}
      {!offer.fits && (
        <p className="mt-3 text-sm/6 text-zinc-700 dark:text-zinc-300" data-no-fit="">
          It can&apos;t be accepted as it is: the threshold heart rate would not be under the max. Change the other one first.
        </p>
      )}
      <div className="mt-4 flex flex-wrap items-center gap-2">
        <Button className={BUSY} disabled={!offer.fits} aria-disabled={busy} onClick={busy ? undefined : onAccept} data-accept={key}>
          {needs === null ? 'Accept' : `Accept with the max of ${valueText(needs.key, needs.value)}`}
        </Button>
        <Button outline className={BUSY} aria-disabled={busy} onClick={busy ? undefined : onDismiss} data-dismiss={key}>Not now</Button>
        {offers === 'open' && <Button outline className={BUSY} aria-disabled={busy} onClick={busy ? undefined : onType}>Type in my own</Button>}
      </div>
    </li>
  )
}

/** One list of suggestions, each accepted or put off by itself. `asking`: a newer list is on its way (after a
 * change): nothing can be pressed on the old one. */
function OfferList({ found, offers, values, asking, onDone, onType }: {
  found: ThresholdOfferList; values: ThresholdValues[]; asking: boolean; offers: ThresholdOffers; onDone: (said: string) => void; onType: (group: Group) => void
}) {
  const change = useThresholdChange()
  const [all, setAll] = useState(false)
  // A first value of today counts for the whole past, and takes the place of the steps of the past.
  const steps = useThresholdOffers('steps').data?.items ?? []
  const shown = offers === 'steps' && !all ? found.items.slice(0, STEPS_SHOWN) : found.items
  return (
    <>
      {change.isError && (
        <Answer key={change.submittedAt} settled={!asking} data-answer={offers}>
          <SaveProblem error={change.error} what={changeProblemText(change.error)} shows="this list and your values show" />
        </Answer>
      )}
      <ul className={`mt-4 grid gap-4 ${offers === 'open' && shown.length > 1 ? 'items-start lg:grid-cols-2' : ''}`} data-offers={offers} data-offers-count={found.items.length}>
        {shown.map((offer) => (
          <Offer key={`${offer.key} ${offer.made_at} ${offer.value}`} offer={offer} offers={offers} values={values} busy={change.isPending || asking}
            replaces={replacedBy(offer, values)}
            hidesSteps={offers === 'open' && offer.back_dated && steps.some((step) => step.key === offer.key && step.value !== offer.value)}
            onType={() => onType(groupOf(offer.key))}
            onAccept={() => change.mutate({ kind: 'accept', offers, accept: offer.needs === null ? [offer] : [offer, offer.needs] },
              { onSuccess: () => onDone(`Accepted: ${longLabel(offer.key)}, ${valueText(offer.key, offer.value)}.`) })}
            onDismiss={() => change.mutate({ kind: 'dismiss', offers, dismiss: offer },
              { onSuccess: () => onDone(offers === 'open' ? 'Put off for 90 days. If the list from your past workouts, further down, has this value too, it stays there.' : 'Left out of the list.') })} />
        ))}
      </ul>
      {shown.length < found.items.length && (
        <Button outline className="mt-4" onClick={() => setAll(true)} data-show-steps="">Show all {found.items.length}</Button>
      )}
    </>
  )
}

function OpenSuggestions({ said, values, onDone, onType }: { said: Said | null; values: ThresholdValues[]; onDone: (said: string) => void; onType: (group: Group) => void }) {
  const query = useThresholdOffers('open')
  const found = query.data
  const files = found === undefined ? null : filesText(found.resting_hr_files)
  const steps = useThresholdOffers('steps')
  const asking = found === undefined || (found.items.length === 0 && steps.isPending) // what "nothing now" says needs both
  return (
    <section className="mt-8" aria-labelledby="open-heading">
      <Subheading id="open-heading">Suggestions</Subheading>
      {files !== null && <Text className="mt-4 max-w-3xl" data-resting-files={found?.resting_hr_files}>{files}</Text>}
      <SaidLine said={said} where="open" settled={!query.isFetching} />
      {asking ? (found === undefined && query.isError
        ? <div className="mt-4"><Problem error={query.error} retry={() => void query.refetch()} /></div>
        : <Text className="mt-4">Looking through your workouts…</Text>)
        : found.items.length === 0 ? <Text className="mt-4" data-offers="open" data-offers-count={0}>{nothingText(steps.data?.items.length ?? 0)}</Text>
          : <OfferList found={found} offers="open" values={values} asking={query.isFetching} onDone={onDone} onType={onType} />}
    </section>
  )
}

function PastSteps({ said, values, onDone, onType }: { said: Said | null; values: ThresholdValues[]; onDone: (said: string) => void; onType: (group: Group) => void }) {
  const query = useThresholdOffers('steps')
  const found = query.data
  if (found === undefined && !query.isError) return null
  const none = found?.items.length === 0
  if (none && said?.where !== 'steps') return null // the answer to the press that emptied it stays
  return (
    <section className="mt-12" aria-labelledby="steps-heading" data-past-steps="">
      <Subheading id="steps-heading">From your past workouts</Subheading>
      <Text className="mt-1 max-w-3xl">
        What the app would have suggested over the years. Go from the top, the oldest, and accept only those you believe.
      </Text>
      <HowItWorks className="mt-1">
        <p>Each one counts from its own time, so your older workouts are judged by what you could do then.</p>
        <p>The list is worked out again after each one. A threshold heart rate shows up once its max is set.</p>
      </HowItWorks>
      <SaidLine said={said} where="steps" settled={!query.isFetching} />
      {found === undefined ? <div className="mt-4"><Problem error={query.error} retry={() => void query.refetch()} /></div>
        : none ? <Text className="mt-4" data-offers="steps" data-offers-count={0}>Nothing is left in this list.</Text>
        : <OfferList found={found} offers="steps" values={values} asking={query.isFetching} onDone={onDone} onType={onType} />}
    </section>
  )
}

function Values({ said, page, onChange, onRemove }: { said: Said | null; page: Thresholds; onChange: (group: Group) => void; onRemove: (key: ThresholdKey, entry: ThresholdStored) => void }) {
  return (
    <section className="mt-8" aria-labelledby="values-heading">
      <Subheading id="values-heading">Your values today</Subheading>
      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        {GROUPS.map((group) => (
          <div key={group.id} className={CARD} data-card={group.id}>
            <div className="mb-3 flex items-center justify-between gap-x-4">
              <h2 className="text-base/7 font-semibold text-zinc-950 dark:text-white">{group.label}</h2>
              <Button outline onClick={() => onChange(group)} data-change={group.id} aria-label={`Change, ${group.label.toLowerCase()}`}>Change</Button>
            </div>
            <SaidLine said={said} where={group.id} settled />
            <ul className={`divide-y divide-zinc-950/5 dark:divide-white/5 ${said?.where === group.id ? 'mt-4' : ''}`}>
              {group.keys.map((key) => {
                const found = page.keys.find((item) => item.key === key)
                return found === undefined ? null : <Value key={key} found={found} onRemove={(entry) => onRemove(key, entry)} />
              })}
            </ul>
            <Meanings keys={group.keys} />
          </div>
        ))}
      </div>
    </section>
  )
}

export default function ThresholdsPage() {
  const me = useMe()
  const page = useThresholds()
  const [form, setForm] = useState<Group | null>(null)
  const [removing, setRemoving] = useState<{ key: ThresholdKey; entry: ThresholdStored } | null>(null)
  const [said, setSaid] = useState<Said | null>(null)
  const say = (where: string) => (text: string) => setSaid((last) => ({ where, text, press: (last?.press ?? 0) + 1 }))
  const type = (group: Group) => {
    setSaid(null)
    setForm(group)
  }
  const found = page.data
  return (
    <div data-thresholds-page="">
      <RefreshProblem query={page} />
      <Heading>Thresholds</Heading>
      <Text className="mt-2">A value changes only when you type it in or accept a suggestion.</Text>
      <HowItWorks className="mt-2">
        <p>Thresholds are what you can hold for a long time, and your heart rates. The load of every workout is worked out
          against them, and fitness and form from the load.</p>
        <p>The suggestions are what your workouts of the last three months say (of a year for a max heart rate). They can be
          wrong: look at the workouts and the warnings of each one first.</p>
        <p>A lower value is never suggested, except for your resting heart rate: your watch saves one with every workout, and
          it goes both ways.</p>
        <p>A resting heart rate changes only the workouts whose load comes from heart rate. A lower one gives the easy ones
          more points; at your threshold heart rate it makes no difference.</p>
      </HowItWorks>
      {found === undefined ? (page.isError
        ? <div className="mt-8"><Problem error={page.error} retry={() => void page.refetch()} /></div>
        : <Text className="mt-8">Loading…</Text>) : (
        <>
          <OpenSuggestions said={said} values={found.keys} onDone={say('open')} onType={type} />
          <Values said={said} page={found} onChange={type} onRemove={(key, entry) => { setSaid(null); setRemoving({ key, entry }) }} />
          <PastSteps said={said} values={found.keys} onDone={say('steps')} onType={type} />
          {form !== null && (
            <ThresholdForm group={form} page={found} firstWorkout={me.data?.first_workout_day ?? null}
              onClose={() => setForm(null)} onSaved={() => { setForm(null); say(form.id)('Saved. The load, fitness and form are worked out again.') }} />
          )}
          {removing !== null && (
            <RemoveAlert id={removing.key} entry={removing.entry} onClose={() => setRemoving(null)}
              onDone={() => { setRemoving(null); say(groupOf(removing.key).id)('Removed. The load, fitness and form are worked out again.') }} />
          )}
        </>
      )}
    </div>
  )
}
