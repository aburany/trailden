// The Garmin sync's words, apart from its markup (GarminSync.tsx) so a test can read them: how the last run went, what
// came, what to do about it, and why a workout didn't come. Every code of the API has its words here.
import type { GarminSync, GarminSyncReason, GarminSyncResult } from '../api/garminSync'
import { due } from '../api/garminSync'
import { formatDay, wallClock } from '../format/units'

/** A moment on the home zone's clock, as the server gives it: "Fri 26 Dec 2026, 14:05". */
export function momentText(moment: string): string {
  return `${formatDay(moment.slice(0, 10))}, ${wallClock(moment)}`
}

function many(count: number, one: string, more: string): string {
  return `${count} ${count === 1 ? one : more}`
}

/** What a run brought: "2 new workouts." */
export function cameText({ counts }: Pick<GarminSync, 'counts'>): string {
  const came = counts.came + counts.simple
  const parts = [came === 0 ? 'Nothing new' : many(came, 'new workout', 'new workouts')]
  if (counts.had > 0) parts.push(`${many(counts.had, 'file was', 'files were')} here already`)
  if (counts.unread > 0) parts.push(`${many(counts.unread, 'file', 'files')} came but can't be read`)
  if (counts.failed > 0) parts.push(`${many(counts.failed, 'workout', 'workouts')} didn't come`)
  return `${parts.join(', ')}.`
}

const KEY_STEPS = 'Run ops/set-secret.sh garmin on the NAS and paste the new key. The sync then starts again by itself within five minutes.'
const WAITS = 'Nothing to do: it tries again by itself.'
const ODD = 'Garmin\'s answer was not what the sync expects. It tries again by itself. If this is still here tomorrow, paste the report of the page Status to Claude.'

type Outcome = { good: boolean; what: string; todo: string | null }

/** How the last run ended, in words, and what he has to do about it (null: nothing worth a line). */
export const OUTCOMES: Record<GarminSyncResult, Outcome> = {
  '': { good: true, what: 'No sync yet.', todo: null },
  ok: { good: true, what: 'It went well.', todo: null },
  more: { good: true, what: 'It went well so far. There is more to fetch: it goes on in a few minutes.', todo: null },
  stopped: { good: true, what: 'It was stopped halfway. It goes on in a few minutes.', todo: null },
  no_key: { good: false, what: 'There is no Garmin key on the NAS.', todo: KEY_STEPS },
  key_rejected: { good: false, what: 'Garmin refused the key. It has expired, or it is wrong.',
    todo: `Make a new key where you made this one, on Garmin's site. ${KEY_STEPS}` },
  token_rejected: { good: false, what: 'Garmin refused the sync\'s login.',
    todo: `It tries again by itself. If this is still here tomorrow, make a new key on Garmin's site. ${KEY_STEPS}` },
  forbidden: { good: false, what: 'Garmin doesn\'t let this key read workouts.',
    todo: `Make a new key on Garmin's site, one that may read activities. ${KEY_STEPS}` },
  rate_limited: { good: false, what: 'Garmin said that it was asked too often.', todo: WAITS },
  service_unavailable: { good: false, what: 'Garmin had a fault on its side, or was far too slow.', todo: WAITS },
  network_error: { good: false, what: 'Garmin couldn\'t be reached, or its answer was cut off.', todo: WAITS },
  not_found: { good: false, what: 'Garmin doesn\'t know the address the sync asks.', todo: ODD },
  http_error: { good: false, what: 'Garmin said no.', todo: ODD },
  bad_token: { good: false, what: 'Garmin\'s login answered oddly.', todo: ODD },
  bad_response: { good: false, what: 'Garmin\'s list couldn\'t be read.', todo: ODD },
  response_too_large: { good: false, what: 'Garmin\'s answer was far too large.', todo: ODD },
  download_not_a_file: { good: false, what: 'Garmin sent something that is no file.', todo: ODD },
  download_too_large: { good: false, what: 'Garmin sent a file that is far too large.', todo: ODD },
  internal_error: { good: false, what: 'The sync itself failed.',
    todo: 'It tries again by itself. If this is still here tomorrow, paste the report of the page Status to Claude.' },
}

const UNKNOWN: Outcome = { good: false, what: 'It ended in a way this page doesn\'t know.', todo: ODD }

export function outcomeOf(result: GarminSyncResult | null): Outcome {
  return result === null ? UNKNOWN : OUTCOMES[result]
}

const LATE_MS = 30 * 60_000

/** The line under the switch: what the sync is doing. */
export function stateText(found: GarminSync, now = Date.now()): string {
  if (!found.enabled) return found.last_run === null ? 'Off.' : 'Off. The workouts that came stay.'
  if (found.running) return 'Syncing now.'
  if (found.asked) return 'Asked for. It starts in a moment.'
  if (found.last_run === null) return 'On. The first sync starts in a moment.'
  if (found.hold_until !== null && found.hold_until === found.next_run) return `On. It asks Garmin again after ${momentText(found.hold_until)}.`
  if (due(found, now)) {
    // The worker looks every five minutes, and a long job of its own may hold it up: not a word before half an hour.
    if (found.next_run !== null && now - Date.parse(found.next_run) > LATE_MS) {
      return `On. The next sync should have begun after ${momentText(found.next_run)}. The page Status says whether the worker runs.`
    }
    return 'On. The next sync starts within five minutes.'
  }
  if (found.next_run === null) return 'On.'
  return `On. The next sync is after ${momentText(found.next_run)}.`
}

/** Why "Sync now" can't be pressed (null: it can). */
export function whyNotNow(found: GarminSync): string | null {
  if (!found.enabled || found.running || found.asked) return null // no button, or the line above says it
  if (found.hold_until !== null) return `"Sync now" works again after ${momentText(found.hold_until)}: until then Garmin is left alone.`
  return null
}

/** Why the server refused the switch or "Sync now". */
export const REFUSALS: Record<string, string> = {
  sync_off: 'The sync is off.',
  sync_running: 'A sync is running already.',
  sync_waiting: 'Garmin is left alone for now.',
  sync_too_soon: 'The last sync was less than five minutes ago. Try again in a moment.',
  sync_taken: 'The sync is on for another account of this app. The Garmin key belongs to one person.',
}

export const REASONS: Record<GarminSyncReason, string> = {
  internal_error: 'the sync itself failed on it',
  key_rejected: 'Garmin refused the key', token_rejected: 'Garmin refused the login',
  forbidden: 'Garmin doesn\'t let the key read it',
  rate_limited: 'Garmin was asked too often',
  not_found: 'Garmin has no file of it', service_unavailable: 'Garmin had a fault on its side',
  http_error: 'Garmin said no', network_error: 'the download was cut off',
  bad_token: 'Garmin\'s login answered oddly', bad_response: 'Garmin\'s answer couldn\'t be read',
  response_too_large: 'the answer was far too large', download_not_a_file: 'Garmin sent something that is no file',
  download_too_large: 'the file is far too large', not_the_workout: 'Garmin sent the file of another workout',
  no_workout_file: 'the download held no workout file', by_hand: 'it was entered by hand', no_samples: 'its file is empty',
}

export function reasonText(reason: GarminSyncReason | null): string {
  return reason === null ? 'a reason this page doesn\'t know' : REASONS[reason]
}

/** The workouts that are not there, besides the ones listed by name. */
export function missingTexts(found: GarminSync): string[] {
  const lines: string[] = []
  if (found.retrying > 0) {
    lines.push(`${many(found.retrying, 'workout', 'workouts')} didn't come yet. The sync tries again by itself.`)
  }
  if (found.no_file > 0) {
    lines.push(`${many(found.no_file, 'workout has', 'workouts have')} no recording at Garmin (entered by hand, or an empty file). ${found.no_file === 1 ? 'It is' : 'They are'} left out until the app is sure how to read Garmin's numbers for such workouts.`)
  }
  return lines
}
