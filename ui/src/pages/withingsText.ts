// The words of the Withings part of the Settings page: how a sign-in ended (the one word in the address he comes back
// to), how the last fetch went (the server's codes) and what it counted. Never a weight, nor anything of Withings'.
import type { Withings, WithingsCounts } from '../api/withings'
import { formatDay, wallClock } from '../format/units'

/** How a sign-in ended (`withings_state.Ending`). A word that is not here says nothing: anyone can write an address.
 * The bad ones are for when there is no working connection (`endingOf`). */
export const ENDINGS: Record<string, { good: boolean; text: string }> = {
  connected: { good: true, text: 'Connected. Your weights are being fetched now.' },
  declined: { good: false, text: 'Not connected: Withings was not given the permission.' },
  late: { good: false, text: 'Not connected: that sign-in was no longer valid. Please sign in again.' },
  no_key: { good: false, text: 'Not connected: the server has no Withings client id and secret.' },
  key_rejected: { good: false, text: 'Not connected: Withings does not accept the client id and secret on the server. Set them again.' },
  code_rejected: { good: false, text: 'Not connected: Withings did not accept the sign-in. Try again; if it keeps failing, compare the return address in your Withings app with the one in ops/README.md.' },
  no_weight: { good: false, text: 'Not connected: the permission for your measurements was left out.' },
  unreachable: { good: false, text: 'Not connected: Withings could not be reached. Try again in a few minutes.' },
  other_account: { good: false, text: 'Not connected: this is another Withings account than the one your stored weights came from. Delete those first, or sign in with the first account.' },
  not_saved: { good: false, text: 'Not connected: the server could not save the login. The status page may say why.' },
  failed: { good: false, text: 'Not connected: Withings answered something the app does not understand.' },
}

/** A sign-in that failed while the connection works (a second tab, an answer that came twice) changed nothing. */
export const UNCHANGED = 'That sign-in didn’t change anything: you are still connected.'

export function endingOf(ending: string, works: boolean): { good: boolean; text: string } {
  const said = ENDINGS[ending]
  return works && !said.good ? { good: true, text: UNCHANGED } : said
}

/** After a disconnect: does Withings know (`withings_state.Told`)? */
export const TOLD: Record<string, { good: boolean; text: string }> = {
  told: { good: true, text: 'Disconnected. Withings has taken the permission back.' },
  not_told: { good: false, text: 'Disconnected here, but Withings couldn’t be told. To take the permission back there: the Withings app, your profile, linked apps.' },
}

/** How a fetch ended, other than well (`codes.WITHINGS_RESULTS`). */
export const RESULTS: Record<string, string> = {
  cut_off: 'The last fetch was cut off in the middle. What it had fetched is kept.',
  list_not_believed: 'Withings\' list suddenly lacks many of your weights, so nothing was deleted here. If you deleted them there yourself: disconnect, and choose to delete them.',
  stopped: 'The last fetch was interrupted: it goes on in a few minutes.',
  login_lost: 'The login is no longer on the server, or can’t be read any more. Connect Withings again.',
  no_storage_key: 'At the last try the server had no encryption key, so nothing was fetched.',
  login_not_saved: 'The server could not save the renewed login: look at the free space on the status page.',
  internal_error: 'The last fetch failed in the app itself.',
  no_key: 'The server has no Withings client id and secret.',
  key_rejected: 'Withings does not accept the client id and secret on the server. Set them again, then press "Fetch now".',
  token_rejected: 'Withings no longer accepts the login. Connect Withings again.',
  forbidden: 'Withings does not allow it: the permission may have been taken back. Connect Withings again.',
  rate_limited: 'Withings asks us to wait.',
  service_unavailable: 'Withings has a problem of its own.',
  network_error: 'Withings could not be reached.',
}

export function resultText(result: string): string | null {
  if (result === '' || result === 'ok') return null
  return RESULTS[result] ?? 'Withings answered something the app does not understand.'
}

export const REFUSED: Record<string, string> = {
  no_key: 'The server has no Withings client id and secret.',
  no_storage_key: 'The server has no encryption key, so the login could not be stored.',
  no_return_address: 'This copy of the app has no address on the web that Withings could send you back to.',
  not_connected: 'Withings is no longer connected.',
  running: 'A fetch is running already.',
  waiting: 'Withings asked us to wait.',
  too_soon: 'The last one was asked for less than five minutes ago.',
  login_file: 'The login could not be deleted from the server, so nothing was changed.',
}

export function many(count: number, one: string, more: string): string {
  return `${count} ${count === 1 ? one : more}`
}

/** He has to sign in again: the login is over, or nothing the app stored can be read (another key). Not while a fetch
 * runs: after a new sign-in it is the fetch that writes the weights again. */
export function mustReconnect(found: Withings): boolean {
  return found.connected && (['login_lost', 'token_rejected', 'forbidden'].includes(found.result)
    || (!found.running && found.unreadable > 0 && found.unreadable === found.scale_weights))
}

/** Weights of the scale that are stored and can't be read; null: none, or there is no key at all (that is said). */
export function unreadableText(found: Withings): string | null {
  if (!found.has_storage_key || found.unreadable === 0 || found.running) return null
  const which = found.unreadable === found.scale_weights ? 'The weights of your scale' : `${many(found.unreadable, 'weight', 'weights')} of your scale`
  // Not believed: the next fetch changes nothing either, and that result says what to do.
  const next = !found.connected || mustReconnect(found) ? ' Connect Withings again and they are fetched again.'
    : found.result === 'list_not_believed' ? '' : ' The next fetch puts that right.'
  return `${which} can’t be read any more: the server’s encryption key or the stored values have changed.${next} What you typed in yourself is not affected.`
}

/** What the last fetch did, in one or two sentences. */
export function countsText(counts: WithingsCounts): string {
  const did = [
    counts.new > 0 ? `${counts.new} new` : '', counts.changed > 0 ? `${counts.changed} corrected` : '',
    counts.removed > 0 ? `${counts.removed} removed` : '',
  ].filter((part) => part !== '')
  const said = did.length === 0 ? 'Nothing new.' : `${did.join(', ')}.`
  const left = counts.doubtful + counts.others + counts.odd
  const why = [
    left > 0 ? ` ${many(left, 'measurement was', 'measurements were')} left out: ${counts.odd === left ? 'no weight the app can read' : 'not surely yours'}.` : '',
    counts.not_believed > 0 ? ` ${many(counts.not_believed, 'weight is', 'weights are')} missing from Withings' list, which may be a mistake of theirs, so nothing was deleted.` : '',
  ]
  return said + why.join('')
}

/** "20 Dec 2026, 09:00", on the clock of the home zone (as the server says it). */
export function momentText(moment: string): string {
  return `${formatDay(moment.slice(0, 10))}, ${wallClock(moment)}`
}

// It fetches twice a day; a day later than that, Home and the page Status say it doesn't work (withings_state).
const LATE_MS = 36 * 3_600_000

/** The line under "Connected". */
export function lastText(found: Withings, now = Date.now()): string {
  if (found.running) return 'Fetching…'
  if (found.last_run_at === null) return 'Not fetched yet.'
  if (found.result === 'ok') {
    const late = now - Date.parse(found.last_run_at) > LATE_MS
      ? ' It should have fetched again since then: the page Status says whether the worker runs.' : ''
    return `Last fetched ${momentText(found.last_run_at)}. ${countsText(found.counts)}${late}`
  }
  const good = found.last_ok_at === null ? '' : `Last fetched ${momentText(found.last_ok_at)}. `
  return `${good}Last tried ${momentText(found.last_run_at)}.`
}
