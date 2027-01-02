// The Withings part of the Settings page (session 1.9): connect, how the last fetch went, "Fetch now", disconnect (and
// whether the weights and nights stay). Connecting leaves the app: he signs in at Withings and comes back to
// `/settings?withings=<word>`, which is said here once and taken out of the address. The words are in withingsText.ts.
import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router'
import { ApiError } from '../api/client'
import { useConnect, useLinkChange, useWithings, type Withings } from '../api/withings'
import { Alert, AlertActions, AlertBody, AlertDescription, AlertTitle } from '../catalyst/alert'
import { Button } from '../catalyst/button'
import { Label } from '../catalyst/fieldset'
import { Subheading } from '../catalyst/heading'
import { Radio, RadioField, RadioGroup } from '../catalyst/radio'
import { Text, TextLink } from '../catalyst/text'
import { Problem, RefreshProblem, SaveProblem } from './Problem'
import { ENDINGS, REFUSED, TOLD, endingOf, lastText, momentText, mustReconnect, nightsRefused, nightsText, resultText, stored, unreadableText } from './withingsText'

const NOTICE = 'mt-4 rounded-lg px-4 py-3 text-sm/6 ring-1'
const PLAIN = `${NOTICE} bg-zinc-50 text-zinc-700 ring-zinc-950/5 dark:bg-white/5 dark:text-zinc-300 dark:ring-white/10`
const AMBER = `${NOTICE} bg-amber-50 text-amber-900 ring-amber-600/20 dark:bg-amber-400/10 dark:text-amber-200 dark:ring-amber-400/20`

function saidNo(error: unknown): string | null {
  return error instanceof ApiError ? REFUSED[error.code] ?? null : null
}

/** How the sign-in he comes back from ended; the word leaves the address, what it says stays until he goes on. */
function useEnding(): string | null {
  const [params, setParams] = useSearchParams()
  const [ending] = useState(() => params.get('withings'))
  useEffect(() => {
    if (!params.has('withings')) return
    setParams((held) => { held.delete('withings'); return held }, { replace: true })
  }, [params, setParams])
  return ending !== null && Object.hasOwn(ENDINGS, ending) ? ending : null
}

function Disconnect({ found, onClose, onTold }: { found: Withings; onClose: () => void; onTold: (told: string | null) => void }) {
  const change = useLinkChange()
  const [keep, setKeep] = useState(true)
  const what = stored(found.scale_weights, found.nights)
  return (
    <Alert open onClose={onClose}>
      <AlertTitle>{found.connected ? 'Disconnect Withings?' : `Delete ${what ?? 'what is stored'} from Withings?`}</AlertTitle>
      <AlertDescription>
        {found.connected
          ? 'The app forgets the login, fetches nothing more, and asks Withings to take the permission back. What you typed in yourself stays.'
          : 'What you typed in yourself stays. If you connect Withings again, they are fetched again.'}
      </AlertDescription>
      {found.connected && what !== null && (
        <AlertBody>
          <RadioGroup value={keep ? 'keep' : 'delete'} onChange={(value: string) => setKeep(value !== 'delete')}
            aria-label="What came from Withings">
            <RadioField><Radio value="keep" data-keep="yes" /><Label>Keep what came from Withings: {what}</Label></RadioField>
            <RadioField><Radio value="delete" data-keep="no" /><Label>Delete it from the app</Label></RadioField>
          </RadioGroup>
        </AlertBody>
      )}
      {change.isError && (
        <div className="mt-4"><SaveProblem error={change.error} what={saidNo(change.error)} shows="this page shows" /></div>
      )}
      <AlertActions>
        <Button plain onClick={onClose}>Cancel</Button>
        <Button color="red" disabled={change.isPending} data-withings-forget=""
          onClick={() => change.mutate({ kind: 'disconnect', keepWeights: found.connected && keep }, {
            onSuccess: (after) => { onTold(after.at_withings ?? null); onClose() },
          })}>
          {!found.connected ? 'Delete' : change.isPending ? 'Disconnecting…' : 'Disconnect'}
        </Button>
      </AlertActions>
    </Alert>
  )
}

export function WithingsSection() {
  const query = useWithings()
  const connect = useConnect()
  const run = useLinkChange()
  const ending = useEnding()
  const [asking, setAsking] = useState(false)
  const [told, setTold] = useState<string | null>(null)
  const found = query.data
  const trouble = found === undefined || !found.connected ? null : resultText(found.result)
  const reconnect = found !== undefined && mustReconnect(found)
  const unread = found === undefined ? null : unreadableText(found)
  const noSleep = found?.connected === true && found.sleep_refused && !reconnect
  const noNights = found === undefined || !found.connected || found.running || reconnect ? null : nightsText(found.nights_result)
  const again = reconnect || noSleep || (found !== undefined && nightsRefused(found))
  const canSignIn = found !== undefined && found.has_key && found.has_storage_key && (!found.connected || again)
  const kept = found === undefined || found.connected ? null : stored(found.scale_weights, found.nights)
  // How the sign-in ended: once it is known whether there is a connection. Connected, and the first fetch is over:
  // no longer news. After a disconnect, that is the news.
  const after = told !== null && found?.connected === false && Object.hasOwn(TOLD, told) ? TOLD[told] : null
  const known = ending !== null && told === null && (found !== undefined || query.isError)
  const news = !known || (ENDINGS[ending].good && found?.running === false) ? null
    : endingOf(ending, found?.connected === true && !reconnect)
  const leaving = connect.isPending || connect.isSuccess
  const signIn = (
    <Button disabled={leaving} onClick={() => connect.mutate()} data-withings-connect="">
      {leaving ? 'Going to Withings…' : again ? 'Connect again' : 'Connect Withings'}
    </Button>
  )
  return (
    <section id="withings" className="mt-12 max-w-md" data-withings={found === undefined ? 'loading' : found.connected ? 'connected' : 'off'}>
      <Subheading>Weight and sleep from Withings</Subheading>
      <Text className="mt-2">
        The app fetches the weights of your Withings scale and the nights of your sleep mat twice a day, and nothing else
        of Withings. They are on the pages <TextLink href="/weight">Weight</TextLink> and <TextLink href="/sleep">Sleep</TextLink>.
        Opening Sleep or Home asks for last night, if it isn’t there yet.
      </Text>
      {after !== null && <p role="status" className={after.good ? PLAIN : AMBER} data-withings-told={told ?? ''}>{after.text}</p>}
      {news !== null && <p role="status" className={news.good ? PLAIN : AMBER} data-withings-ending={ending ?? ''}>{news.text}</p>}
      {found === undefined && (query.isError
        ? <div className="mt-4"><Problem error={query.error} retry={() => void query.refetch()} /></div>
        : <Text className="mt-4">Loading…</Text>)}
      {found !== undefined && (
        <>
          {query.isError && <div className="mt-4"><RefreshProblem query={query} /></div>}
          {found.connected && (
            <Text className="mt-4" data-withings-last="">
              {!reconnect && <strong className="font-medium text-zinc-950 dark:text-white">Connected. </strong>}{lastText(found)}
            </Text>
          )}
          {trouble !== null && !found.running && found.has_storage_key && (
            <p role="status" className={AMBER} data-withings-trouble={found.result}>
              {trouble}
              {found.counts.withings_status > 0 && ` (Withings' number for it: ${found.counts.withings_status}.)`}
              {!reconnect && found.hold_until !== null && ` The app tries again ${momentText(found.hold_until)}.`}
            </p>
          )}
          {!found.has_key && (
            <Text className="mt-4" data-withings-no-key="">
              Not set up on this server. You can still type your weights in yourself.
            </Text>
          )}
          {!found.has_storage_key && (
            <p role="status" className={AMBER} data-withings-no-storage-key="">
              What comes from Withings is stored encrypted, and the server’s encryption key is missing. Until it is there, the
              app fetches nothing and can’t show the weights and nights it has. If you kept a copy of the key, put it back first:
              “Lost or changed key” in the app’s operations guide says how. If not, ops/bootstrap.sh on the server makes a new one; then connect
              Withings again. The weights you typed in yourself are not affected.
            </p>
          )}
          {unread !== null && <p role="status" className={AMBER} data-withings-unreadable={found.unreadable + found.unreadable_nights}>{unread}</p>}
          {noNights !== null && (
            <p role="status" className={AMBER} data-withings-nights-trouble={found.nights_result}>
              {noNights}
              {found.counts.withings_status > 0 && ` (Withings' number for it: ${found.counts.withings_status}.)`}
            </p>
          )}
          {noSleep && (
            <p role="status" className={AMBER} data-withings-no-sleep="">
              Withings doesn’t let the app read your sleep: the permission for your activity was left out when you signed in. Your weights
              still come. Connect again and leave it on, and your nights come too.
            </p>
          )}
          {canSignIn && (
            <Text className="mt-4" data-withings-asks="">
              Withings will ask you for two permissions: your measurements, which the weights are part of, and your
              activity, which sleep is part of. Without the second one your weights still come, and your nights don’t.
            </Text>
          )}
          <div className="mt-4 flex flex-wrap items-center gap-3">
            {canSignIn && signIn}
            {found.connected && !reconnect && found.has_storage_key && (
              <Button disabled={found.running || run.isPending} onClick={() => run.mutate({ kind: 'run' })} data-withings-run="">
                {found.running ? 'Fetching…' : 'Fetch now'}
              </Button>
            )}
            {found.connected && <Button outline onClick={() => setAsking(true)} data-withings-disconnect="">Disconnect</Button>}
          </div>
          {kept !== null && (
            <div className="mt-6" data-withings-kept={found.scale_weights + found.nights}>
              <Text>{kept} from Withings {found.scale_weights + found.nights === 1 ? 'is' : 'are'} still in the app.</Text>
              {/* A quiet link, not a button: nobody comes here for it, and it deletes a lot. It still asks first. */}
              <button type="button" onClick={() => setAsking(true)} data-withings-disconnect=""
                className="mt-1 rounded text-sm/6 text-zinc-500 underline decoration-zinc-500/40 hover:text-zinc-950 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-500 dark:text-zinc-400 dark:hover:text-white">
                Delete them…
              </button>
            </div>
          )}
          {connect.isError && <div className="mt-4"><SaveProblem error={connect.error} what={saidNo(connect.error)} shows="this page shows" /></div>}
          {run.isError && <div className="mt-4"><SaveProblem error={run.error} what={saidNo(run.error)} shows="this page shows" /></div>}
          {asking && <Disconnect found={found} onClose={() => setAsking(false)} onTold={setTold} />}
        </>
      )}
    </section>
  )
}
