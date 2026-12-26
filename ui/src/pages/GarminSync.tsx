// The Garmin sync's part of the page Settings: the switch, "Sync now", how the last run went in plain words, and the
// workouts that didn't come. It asks for its own data, so nothing here can keep the rest of the page from showing.
import { Button } from '../catalyst/button'
import { Description, Label } from '../catalyst/fieldset'
import { Subheading } from '../catalyst/heading'
import { Switch, SwitchField } from '../catalyst/switch'
import { Text } from '../catalyst/text'
import { ApiError } from '../api/client'
import { busy, useGarminSync, useSyncChange, type GarminSync } from '../api/garminSync'
import { formatDay } from '../format/units'
import { REFUSALS, cameText, missingTexts, momentText, outcomeOf, reasonText, stateText, whyNotNow } from './garminSyncText'
import { Problem, RefreshProblem, SaveProblem } from './Problem'

function LastRun({ found }: { found: GarminSync }) {
  if (found.last_run === null) return null
  const outcome = outcomeOf(found.result)
  const came = found.counts.listed > 0 || outcome.good ? ` ${cameText(found)}` : ''
  return (
    <div className="mt-4 space-y-2" data-sync-last={found.result ?? 'unknown'}>
      <Text>Last sync: {momentText(found.last_run)}. {outcome.good && <>{outcome.what}{came}</>}</Text>
      {!outcome.good && (
        <div role="status" data-sync-problem="" className="rounded-lg bg-amber-50 px-4 py-3 text-sm/6 text-amber-900 ring-1 ring-amber-600/20 dark:bg-amber-400/10 dark:text-amber-200 dark:ring-amber-400/20">
          <p className="font-medium">{outcome.what}{found.result !== null && ` (${found.result})`}</p>
          {outcome.todo !== null && found.enabled && <p className="mt-1">{outcome.todo}</p>}
          {found.failing_since !== null && <p className="mt-1">It has failed since {momentText(found.failing_since)}.</p>}
        </div>
      )}
      {found.came_total > 0 && (
        <Text data-sync-total={found.came_total}>
          {found.came_total === 1 ? '1 workout has' : `${found.came_total} workouts have`} come this way so far.
        </Text>
      )}
    </div>
  )
}

function Missing({ found }: { found: GarminSync }) {
  const lines = missingTexts(found)
  const more = found.given_up - found.missed.length
  if (lines.length === 0 && found.given_up === 0) return null
  return (
    <div className="mt-4 space-y-2" data-sync-missing="">
      {lines.map((line) => <Text key={line}>{line}</Text>)}
      {found.given_up > 0 && (
        <>
          <Text>Tried several times and given up. &quot;Sync now&quot; tries them once more:</Text>
          <ul className="list-disc space-y-1 pl-5 text-sm/6 text-zinc-500 dark:text-zinc-400">
            {found.missed.map((one) => (
              <li key={one.id} className="wrap-anywhere" data-sync-missed="">
                {one.name ?? 'A workout without a title'}
                {one.local_start !== null && `, ${formatDay(one.local_start.slice(0, 10))}`}: {reasonText(one.reason)}
              </li>
            ))}
            {more > 0 && <li>and {more} more</li>}
          </ul>
        </>
      )}
    </div>
  )
}

function Body({ found }: { found: GarminSync }) {
  const change = useSyncChange()
  const { error, variables: pressed } = change
  const why = whyNotNow(found)
  const what = error instanceof ApiError ? REFUSALS[error.code] ?? null : null
  return (
    <>
      <SwitchField className="mt-4">
        <Label>Sync with Garmin</Label>
        <Description>New workouts come by themselves: the app asks Garmin once an hour.</Description>
        <Switch checked={found.enabled} disabled={change.isPending} data-sync-switch=""
          onChange={(on) => change.mutate(on ? 'on' : 'off')} />
      </SwitchField>
      <div aria-live="polite" className="mt-4">
        <Text data-sync-state={found.running ? 'running' : found.asked ? 'asked' : found.enabled ? 'on' : 'off'}>{stateText(found)}</Text>
      </div>
      <LastRun found={found} />
      <Missing found={found} />
      {found.enabled && (
        <div className="mt-6 space-y-2">
          <Button outline disabled={busy(found) || why !== null || change.isPending} data-sync-now=""
            onClick={() => change.mutate('now')}>
            Sync now
          </Button>
          {why !== null && <Text>{why}</Text>}
        </div>
      )}
      {error !== null && (
        <div className="mt-4">
          <SaveProblem error={error} what={what} shows={pressed === 'now' ? 'the last sync shows' : 'the switch shows'} />
        </div>
      )}
    </>
  )
}

export function GarminSyncSection() {
  const sync = useGarminSync()
  return (
    <section className="mt-12 max-w-md" data-garmin-sync="">
      <Subheading>Garmin</Subheading>
      {sync.data === undefined ? (
        <div className="mt-2">
          {sync.isPending ? <Text>Loading…</Text> : <Problem error={sync.error} retry={() => void sync.refetch()} />}
        </div>
      ) : (
        <>
          <div className="mt-4 empty:hidden"><RefreshProblem query={sync} /></div>
          <Body found={sync.data} />
        </>
      )}
    </section>
  )
}
