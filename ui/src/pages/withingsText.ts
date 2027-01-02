// The words of the Withings part of the Settings page: how a sign-in ended (the one word in the address he comes back
// to), how the last fetch went (the server's codes) and what it counted. Never a weight or a night, nor anything of Withings'.
import type { Withings, WithingsCounts } from '../api/withings'
import { formatDay, wallClock } from '../format/units'

/** How a sign-in ended (`withings_state.Ending`). A word that is not here says nothing: anyone can write an address.
 * The bad ones are for when there is no working connection (`endingOf`). */
export const ENDINGS: Record<string, { good: boolean; text: string }> = {
  connected: { good: true, text: 'Connected. Your weights and your nights are being fetched now.' },
  declined: { good: false, text: 'Not connected: Withings was not given the permission.' },
  late: { good: false, text: 'Not connected: that sign-in was no longer valid. Please sign in again.' },
  no_key: { good: false, text: 'Not connected: the server has no Withings client id and secret.' },
  key_rejected: { good: false, text: 'Not connected: Withings does not accept the client id and secret on the server. Set them again.' },
  code_rejected: { good: false, text: 'Not connected: Withings did not accept the sign-in. Try again; if it keeps failing, compare the return address in your Withings app with the one in ops/README.md.' },
  no_weight: { good: false, text: 'Not connected: the permission for your measurements was left out.' },
  unreachable: { good: false, text: 'Not connected: Withings could not be reached. Try again in a few minutes.' },
  other_account: { good: false, text: 'Not connected: this is another Withings account than the one your stored weights and nights came from. Delete those first, or sign in with the first account.' },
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
  nights_not_believed: 'Withings\' list suddenly lacks many of your nights, so none was deleted here. If you deleted them there yourself: disconnect, and choose to delete them.',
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

const NOT_ALLOWED = ['forbidden', 'token_rejected']

/** The nights alone are not allowed any more, while the weights come: a new sign-in may help. */
export function nightsRefused(found: Withings): boolean {
  return found.connected && NOT_ALLOWED.includes(found.nights_result)
}

/** Why the nights alone could not be fetched the last time, while the weights came (`nights_result`); null: they could. */
export function nightsText(result: string): string | null {
  if (result === '') return null
  if (result === 'nights_not_believed') return RESULTS.nights_not_believed
  const why = NOT_ALLOWED.includes(result) ? 'Withings didn’t allow it'
    : result === 'service_unavailable' || result === 'network_error' ? 'Withings didn’t answer' : 'Withings answered something the app does not understand'
  const then = NOT_ALLOWED.includes(result) ? ' If it stays so, connect Withings again.' : ''
  return `Your weights came, your nights didn’t: ${why}. The app tries again.${then}`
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

/** "12 weights and 30 nights", or the one of the two there is; null: neither. */
export function stored(weights: number, nights: number): string | null {
  const said = [weights > 0 ? many(weights, 'weight', 'weights') : '', nights > 0 ? many(nights, 'night', 'nights') : ''].filter((part) => part !== '')
  return said.length === 0 ? null : said.join(' and ')
}

/** He has to sign in again: the login is over, or nothing the app stored can be read (another key). Not while a fetch
 * runs: after a new sign-in it is the fetch that writes the weights and the nights again. */
export function mustReconnect(found: Withings): boolean {
  return found.connected && (['login_lost', 'token_rejected', 'forbidden'].includes(found.result)
    || (!found.running && found.unreadable + found.unreadable_nights > 0
      && found.unreadable === found.scale_weights && found.unreadable_nights === found.nights))
}

/** Weights and nights that are stored and can't be read; null: none, or there is no key at all (that is said). */
export function unreadableText(found: Withings): string | null {
  const said = stored(found.unreadable, found.unreadable_nights)
  if (!found.has_storage_key || said === null || found.running) return null
  const all = found.unreadable === found.scale_weights && found.unreadable_nights === found.nights
  const which = all ? `Everything from Withings (${said})` : `${said} from Withings`
  // Not believed: the next fetch changes nothing either, and that result says what to do.
  const next = !found.connected || mustReconnect(found) ? ' Connect Withings again and they are fetched again.'
    : found.result === 'list_not_believed' || found.nights_result === 'nights_not_believed' ? '' : ' The next fetch puts that right.'
  return `${which} can’t be read any more: the server’s encryption key or the stored values have changed.${next} The weights you typed in yourself are not affected.`
}

/** What the last fetch did, in a few short sentences. A time in bed counts as a night here, a nap too. */
export function countsText(counts: WithingsCounts): string {
  const did = (name: string, added: number, changed: number, removed: number) => {
    const parts = [added > 0 ? `${added} new` : '', changed > 0 ? `${changed} corrected` : '', removed > 0 ? `${removed} removed` : ''].filter((part) => part !== '')
    return parts.length === 0 ? [] : [`${name}: ${parts.join(', ')}.`]
  }
  const both = [
    ...did('Weights', counts.new, counts.changed, counts.removed),
    ...did('Nights', counts.nights_new, counts.nights_changed, counts.nights_removed),
  ]
  const said = both.length === 0 ? 'Nothing new.' : both.join(' ')
  const left = counts.doubtful + counts.others + counts.odd
  const away = counts.nights_others + counts.nights_odd
  const why = [
    left > 0 ? ` ${many(left, 'measurement was', 'measurements were')} left out: ${counts.odd === left ? 'no weight the app can read' : 'not surely yours'}.` : '',
    counts.not_believed > 0 ? ` ${many(counts.not_believed, 'weight is', 'weights are')} missing from Withings' list, which may be a mistake of theirs, so nothing was deleted.` : '',
    away > 0 ? ` ${many(away, 'time in bed was', 'times in bed were')} left out: ${counts.nights_odd === away ? 'nothing the app can read' : 'not from a sleep mat'}.` : '',
    counts.nights_not_believed > 0 ? ` ${many(counts.nights_not_believed, 'night is', 'nights are')} missing from Withings' list, which may be a mistake of theirs, so none was deleted.` : '',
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
