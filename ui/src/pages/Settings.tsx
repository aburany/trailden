// Settings: the home time zone, the Garmin sync (GarminSync.tsx) and the account's facts (AccountFacts.tsx), each a part of
// its own. Saving the zone is the first unsafe call (`PUT /api/v1/me/home-zone`, with the CSRF
// token from `GET me`). A refusal shows the API's code.
import { useEffect, useMemo, useState, type FormEvent } from 'react'
import { Button } from '../catalyst/button'
import { Description, ErrorMessage, Field, Label } from '../catalyst/fieldset'
import { Heading, Subheading } from '../catalyst/heading'
import { Input } from '../catalyst/input'
import { Text, TextLink } from '../catalyst/text'
import { ApiError, holdReloads } from '../api/client'
import { useMe, useSetHomeZone } from '../api/me'
import { formatDay } from '../format/units'
import { AccountFacts } from './AccountFacts'
import { GarminSyncSection } from './GarminSync'
import { Problem, RefreshProblem, SaveProblem } from './Problem'
import { WithingsSection } from './WithingsSection'

const MESSAGES: Record<string, string> = {
  zone_refused: 'That is not a time zone name, such as Europe/Budapest.',
  invalid_request: 'That is not a time zone name, such as Europe/Budapest.',
  busy: 'The app is working on your numbers. Try again in a minute.',
}

function zones(): string[] {
  try {
    return Intl.supportedValuesOf('timeZone')
  } catch {
    return []
  }
}

export default function Settings() {
  const me = useMe()
  const save = useSetHomeZone()
  const [zone, setZone] = useState('')
  const suggestions = useMemo(zones, [])
  // Only when the stored zone changes: every answer of `me` is a new object (its CSRF token is masked anew),
  // and a refetch must not overwrite what is being typed.
  const stored = me.data?.home_zone
  useEffect(() => {
    if (stored !== undefined) setZone(stored)
  }, [stored])

  const typing = stored !== undefined && zone !== '' && zone.trim() !== stored
  useEffect(() => (typing ? holdReloads() : undefined), [typing])

  if (me.isPending) return <Text>Loading…</Text>
  if (me.data === undefined) return <Problem error={me.error} retry={() => void me.refetch()} />

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!save.isPending) save.mutate(zone.trim())
  }
  const error = save.error instanceof ApiError ? save.error : null
  return (
    <>
      <RefreshProblem query={me} />
      <Heading>Settings</Heading>
      <form onSubmit={submit} className="mt-8 max-w-md space-y-6" data-form="home-zone">
        <Field>
          <Label>Home time zone</Label>
          <Description>
            The day of a workout whose file recorded no time zone. Changing it moves the days of those workouts, and
            the numbers of the days that move are worked out again.
          </Description>
          <Input
            name="home_zone"
            value={zone}
            list="time-zones"
            autoComplete="off"
            spellCheck={false}
            invalid={error !== null}
            onChange={(event) => setZone(event.target.value)}
          />
          {error && (
            <ErrorMessage data-error-code={error.code}>
              {MESSAGES[error.code] ?? 'The server refused it.'} ({error.code})
            </ErrorMessage>
          )}
        </Field>
        <datalist id="time-zones">
          {suggestions.map((name) => (
            <option key={name} value={name} />
          ))}
        </datalist>
        {save.isError && error === null && <SaveProblem error={save.error} />}
        <div className="flex items-center gap-4">
          {/* Said, not `disabled`: that would take the focus off the button he just pressed. */}
          <Button type="submit" aria-disabled={save.isPending}>
            Save
          </Button>
          {save.isSuccess && (
            <Text data-saved={save.data.home_zone}>
              Saved: {save.data.home_zone}, where today is {formatDay(save.data.today)}.
            </Text>
          )}
        </div>
      </form>
      <section className="mt-12 max-w-md">
        <Subheading>Thresholds</Subheading>
        <Text className="mt-2">
          Your threshold pace and power and your heart rates: what the load of every workout is worked out with.
        </Text>
        <Text className="mt-2"><TextLink href="/thresholds" data-to-thresholds="">Set your thresholds</TextLink></Text>
      </section>
      <GarminSyncSection />
      <WithingsSection />
      <AccountFacts />
    </>
  )
}
