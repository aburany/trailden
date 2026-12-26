// The thresholds page's own rules and words, apart from its markup (Thresholds.tsx, ThresholdForm.tsx) so a test can
// read them: how a value is shown and typed in people's units (a pace as 4:35, never metres per second), what each
// is used for, what a new value will do (which days it counts for), why the server refused one, and the words for a
// suggestion's reasons and warnings.
import { ApiError } from '../api/client'
import type {
  ThresholdEvidence, ThresholdInForce, ThresholdKey, ThresholdOffer, ThresholdOfferList, ThresholdStored, ThresholdValues, ThresholdWarning,
} from '../api/thresholds'
import { duration, formatDay, pace, type Day, type PacePer } from '../format/units'
import { SPORTS } from '../sport'

type Unit = { kind: 'pace'; per: PacePer } | { kind: 'number'; unit: string }
export type KeyInfo = { label: string; unit: Unit; use: string }

const BPM: Unit = { kind: 'number', unit: 'bpm' }
const COPY = 'Until you set one, the same as for running (or cycling).'

/** What each value is, and what the app does with it and without it. */
export const KEYS: Record<ThresholdKey, KeyInfo> = {
  'run.critical_speed': { label: 'Threshold pace', unit: { kind: 'pace', per: 1000 },
    use: 'The pace you can hold for about an hour, on the flat. A run\'s load comes from its pace against this one, hills counted. Without it: from your heart rate, else a fixed number of points an hour.' },
  'run.threshold_hr': { label: 'Threshold heart rate', unit: BPM,
    use: 'For a run with no usable pace. It needs your max heart rate too. Without them such a run gets a fixed number of points an hour.' },
  'run.max_hr': { label: 'Max heart rate', unit: BPM,
    use: 'The highest you reach when running. It goes with the threshold heart rate, and tells which runs were hard.' },
  'ride.ftp': { label: 'Threshold power (FTP)', unit: { kind: 'number', unit: 'W' },
    use: 'The power you can hold for about an hour. A ride\'s load comes from its power against this. Without it, or without a power meter: from your heart rate, else a fixed number of points an hour.' },
  'ride.threshold_hr': { label: 'Threshold heart rate', unit: BPM,
    use: 'For a ride without power. It needs your max heart rate too. Without them such a ride gets a fixed number of points an hour.' },
  'ride.max_hr': { label: 'Max heart rate', unit: BPM,
    use: 'The highest you reach when cycling, often a little lower than running. It goes with the threshold heart rate, and tells which rides were hard.' },
  'swim.css': { label: 'Threshold pace (critical swim speed)', unit: { kind: 'pace', per: 100 },
    use: 'The pace you can hold for about half an hour. A swim\'s load comes from its pace against this. The app never suggests one: type in yours. Without it: from your heart rate, else a fixed number of points an hour.' },
  'swim.threshold_hr': { label: 'Threshold heart rate', unit: BPM, use: `For a swim with no usable pace. ${COPY}` },
  'swim.max_hr': { label: 'Max heart rate', unit: BPM, use: `It goes with the threshold heart rate. ${COPY}` },
  'other.threshold_hr': { label: 'Threshold heart rate', unit: BPM,
    use: `The load of a hike, a ski tour or a row comes from your heart rate. ${COPY} Without one: a fixed number of points an hour.` },
  'other.max_hr': { label: 'Max heart rate', unit: BPM, use: `It goes with the threshold heart rate. ${COPY}` },
  'athlete.resting_hr': { label: 'Resting heart rate', unit: BPM,
    use: 'Your heart rate when you wake up. It is part of every load that comes from heart rate, in all sports. Until you type in yours or accept a suggestion, the app uses a guess.' },
}

export type Group = { id: string; label: string; keys: ThresholdKey[] }

/** The page's cards, and the values that are typed in together. */
export const GROUPS: Group[] = [
  { id: 'run', label: 'Running', keys: ['run.critical_speed', 'run.threshold_hr', 'run.max_hr'] },
  { id: 'ride', label: 'Cycling', keys: ['ride.ftp', 'ride.threshold_hr', 'ride.max_hr'] },
  { id: 'swim', label: 'Swimming', keys: ['swim.css', 'swim.threshold_hr', 'swim.max_hr'] },
  { id: 'other', label: 'Other sports', keys: ['other.threshold_hr', 'other.max_hr'] },
  { id: 'body', label: 'All sports', keys: ['athlete.resting_hr'] },
]

export function groupOf(key: ThresholdKey): Group {
  const found = GROUPS.find((group) => group.keys.includes(key))
  if (found === undefined) throw new Error('a threshold without a card')
  return found
}

/** "Threshold heart rate, cycling": a value named outside its card. */
export function longLabel(key: ThresholdKey): string {
  const { id, label } = groupOf(key)
  return id === 'body' ? KEYS[key].label : `${KEYS[key].label}, ${label.toLowerCase()}`
}

/** A value for reading: "4:35 /km", "1:52 /100 m", "250 W", "172 bpm". */
export function valueText(key: ThresholdKey, value: number): string {
  const { unit } = KEYS[key]
  return unit.kind === 'pace' ? pace(value, unit.per) : `${Math.round(value)} ${unit.unit}`
}

export function unitText(key: ThresholdKey): string {
  const { unit } = KEYS[key]
  return unit.kind === 'pace' ? `min per ${unit.per === 1000 ? 'km' : `${unit.per} m`}` : unit.unit
}

const PACE = /^(\d{1,2}):([0-5]\d)$/
const NUMBER = /^\d{1,4}([.,]\d{1,2})?$/
const WHOLE = /^\d{1,4}$/

/** A heart rate is typed and shown in whole beats. */
export function isHeartRate(key: ThresholdKey): boolean {
  return key.endsWith('_hr')
}

/** What was typed, in the server's units: a pace as "4:35", a number ("250", "250,5"; whole beats for a heart rate). null: an empty field;
 * undefined: not a value. */
export function typedValue(key: ThresholdKey, text: string): number | null | undefined {
  const trimmed = text.trim()
  if (trimmed === '') return null
  const { unit } = KEYS[key]
  if (unit.kind === 'number') {
    const value = (isHeartRate(key) ? WHOLE : NUMBER).test(trimmed) ? Number(trimmed.replace(',', '.')) : 0
    return value > 0 ? value : undefined
  }
  const found = PACE.exec(trimmed)
  const seconds = found === null ? 0 : Number(found[1]) * 60 + Number(found[2])
  return seconds > 0 ? unit.per / seconds : undefined
}

/** How a value is typed: "4:35", "250". */
export function exampleText(key: ThresholdKey): string {
  const { unit } = KEYS[key]
  if (unit.kind === 'pace') return unit.per === 100 ? '1:52' : '4:35'
  if (unit.unit === 'W') return '250'
  if (key === 'athlete.resting_hr') return '52'
  return key.endsWith('.max_hr') ? '190' : '172'
}

/** The slowest and the fastest pace, or the lowest and the highest number, that can be typed in. */
export function limitsText({ key, low, high }: Pick<ThresholdValues, 'key' | 'low' | 'high'>): string {
  const { unit } = KEYS[key]
  if (unit.kind === 'pace') return `Between ${duration(unit.per / high)} and ${duration(unit.per / low)} ${unitText(key)}.`
  return `Between ${low} and ${high} ${unit.unit}.`
}

/** A day a value counts from; null is every past workout. */
export function sinceText(since: Day | null): string {
  return since === null ? 'for all your past workouts' : `from ${formatDay(since)}`
}

/** Where a value in force came from: "Typed in, from Mon 5 Jan 2026". */
export function sourceText(found: ThresholdInForce): string {
  const from = found.back_dated && found.since !== null ? `from your first workout, ${formatDay(found.since)}` : sinceText(found.since)
  switch (found.source) {
    case 'typed': return `Typed in, ${from}`
    case 'accepted': return `A suggestion you accepted, ${from}`
    case 'copied_from_run': return `The same as for running, ${from}`
    case 'copied_from_ride': return `The same as for cycling, ${from}`
    case 'assumed': return 'A guess, until you type in yours or accept a suggestion'
  }
}

/** Orders days the way values count: "all past workouts" (null) before every day. */
function before(a: Day | null, b: Day | null): boolean {
  return b !== null && (a === null || a < b)
}

/** The stored value that ends a new one typed for `since`: the first that starts later, or null. A value for all
 * past workouts takes the place of one that counts from the first workout, and of an accepted first value (`back_dated`:
 * its day can be later, the first workout with a file). The server does the same. */
export function nextAfter(entries: ThresholdStored[], since: Day | null, firstWorkout: Day | null): ThresholdStored | null {
  return entries.find((entry) => before(since, entry.since)
    && !(since === null && (entry.back_dated || (entry.since !== null && firstWorkout !== null && entry.since <= firstWorkout)))) ?? null
}

/** The value he typed in that accepting a suggestion would replace: one for the same day. */
export function replacedBy(offer: Pick<ThresholdOffer, 'key' | 'since' | 'back_dated'>, keys: ThresholdValues[]): ThresholdStored | null {
  if (offer.back_dated) return null
  return keys.find(({ key }) => key === offer.key)?.entries.find((entry) => entry.since === offer.since && !entry.accepted) ?? null
}

/** What a new value would count for, when it is not simply "from then on": said while it is typed. */
export function effectText(key: ThresholdKey, entries: ThresholdStored[], since: Day | null, firstWorkout: Day | null): string | null {
  const next = nextAfter(entries, since, firstWorkout)
  if (next === null) return null
  return `This one counts until ${formatDay(next.since)}, where your ${valueText(key, next.value)} starts.`
}

/** Why a threshold heart rate and a max typed for a day don't go with the stored ones: the first day on which the
 * threshold would not be under the max, in words. null: they do (or the group has no such pair). */
export function clashText(keys: ThresholdValues[], typed: Partial<Record<ThresholdKey, number>>, since: Day | null,
  group: string, firstWorkout: Day | null): string | null {
  const line = (key: ThresholdKey): { since: Day | null; value: number }[] => {
    const stored = keys.find((found) => found.key === key)?.entries ?? []
    const value = typed[key]
    if (value === undefined) return stored
    const kept = stored.filter((entry) => entry.since !== since
      && (!before(since, entry.since) || nextAfter([entry], since, firstWorkout) !== null))
    return [...kept, { since, value }].sort((a, b) => (before(a.since, b.since) ? -1 : before(b.since, a.since) ? 1 : 0))
  }
  const [threshold, top] = [line(`${group}.threshold_hr` as ThresholdKey), line(`${group}.max_hr` as ThresholdKey)]
  const at = (found: { since: Day | null; value: number }[], day: Day | null) =>
    found.filter((entry) => !before(day, entry.since)).at(-1)?.value
  const days = [...threshold, ...top].map((entry) => entry.since).sort((a, b) => (before(a, b) ? -1 : before(b, a) ? 1 : 0))
  for (const day of days) {
    const [low, high] = [at(threshold, day), at(top, day)]
    if (low !== undefined && high !== undefined && low >= high) {
      const when = day === null ? 'For your past workouts' : `From ${formatDay(day)}`
      return `${when} the threshold would be ${Math.round(low)} bpm and the max ${Math.round(high)} bpm: a threshold must be under the max.`
    }
  }
  return null
}

const REFUSED: Record<string, string> = {
  day_refused: 'A day up to today.',
  repeated_key: 'Typed twice.',
  beats_not_whole: 'Whole beats only.',
  threshold_not_under_max: 'A threshold heart rate must be under the max heart rate, on every day both count.',
}

/** The server's refusal of what was typed, by field: a value's key, or `since`. */
export function refusals(error: unknown, sent: ThresholdKey[], keys: ThresholdValues[]): Partial<Record<ThresholdKey | 'since', string>> {
  const out: Partial<Record<ThresholdKey | 'since', string>> = {}
  if (!(error instanceof ApiError)) return out
  for (const { loc, type } of error.detail) {
    if (loc[1] === 'since') out.since = REFUSED[type] ?? 'Not a day.'
    if (loc[1] !== 'values' || typeof loc[2] !== 'number') continue
    const found = keys.find(({ key }) => key === sent[loc[2] as number])
    if (found !== undefined) out[found.key] = REFUSED[type] ?? limitsText(found)
  }
  return out
}

/** A change the server refused as a whole, by its code. */
export const CHANGE_PROBLEMS: Record<string, string> = {
  busy: 'The app is working out your numbers right now, so nothing was changed. Try again in a moment.',
  suggestion_gone: 'This suggestion has changed since the page showed it, so nothing was changed. The list is up to date now.',
  threshold_not_under_max: 'Nothing was changed: a threshold heart rate would no longer be under its max heart rate. Remove the other one first, or type in another max for the same day.',
  max_needed: 'Nothing was changed: a threshold heart rate counts together with this max. Remove the threshold first, or type in another max for the same day.',
  entry_changed: 'Nothing was removed: this value was changed since the page showed it. The list behind this window has the value of now.',
  one_at_a_time: 'Nothing was changed: suggestions are accepted one at a time.',
  not_found: 'This value is gone already.',
}

export function changeProblemText(error: unknown): string | null {
  return error instanceof ApiError ? CHANGE_PROBLEMS[error.code] ?? null : null
}

/** What to look at before accepting. */
export const WARNINGS: Record<ThresholdWarning, string> = {
  first_max_hr: 'Your real max is probably higher than this. If you know yours, type it in instead.',
  single_activity: 'It rests on one workout only: no second one comes close.',
  possible_hr_spike: 'The highest peaks stand well above every other workout: the strap or the watch may have misread them.',
  short_hr_window: 'A workout it rests on has less than 20 minutes of heart rate without a pause.',
  cadence_lock_nearby: 'In a run of that time the watch counted steps instead of heartbeats. That run is left out, but look at the others.',
  gpx_altitude: 'The hills of a run it rests on come from GPS height, which makes its pace look faster than it was.',
  few_days: 'It rests on fewer than two weeks of days. More days would make it surer.',
  watch_hardly_changes: 'Your watch saved nearly the same number all year. That may be a setting in the watch, not something it measured.',
  watches_differ: 'You wore two watches in that time, and they don\'t agree.',
  accept_with_max_hr: 'It fits only under the max heart rate suggested with it: the two are accepted together.',
}

/** How a suggested value was worked out. */
export function basisText(offer: ThresholdOffer): string {
  switch (offer.basis) {
    case 'best_20min_power_x095': return '95 % of your best 20 minutes of power'
    case 'critical_speed_2param_3to20min': return 'from your fastest 3 to 20 minutes, hills counted'
    case 'best_20min_speed_x095': return '95 % of the speed of your fastest 20 minutes, hills counted'
    case 'best_20min_hr_x095': return '95 % of your highest 20 minutes of heart rate'
    case 'robust_max_5s_hr': return 'the second highest peak of your workouts of a year'
    case 'median_watch_resting_hr': return 'the middle one of the resting heart rates your watch saved with your workouts, one a day'
    default: return 'from your workouts'
  }
}

/** What a suggested value would take the place of: his own, or for the resting heart rate the app's guess (which
 * counts while none is set). */
export function insteadText({ key, in_force: now, step_before: step }: Pick<ThresholdOffer, 'key' | 'in_force' | 'step_before'>, keys: ThresholdValues[]): string {
  const guess = guessOf(key, keys)
  const old = now !== null ? `instead of your ${valueText(key, now)}`
    : guess !== null ? `a first value, instead of the app's guess of ${valueText(key, guess)}` : 'a first value: none is set'
  return step !== null && step !== now ? `${old}, after ${valueText(key, step)} in the step before` : old
}

/** The app's guess for a value of which none is set today (the resting heart rate only), or null. */
function guessOf(key: ThresholdKey, keys: ThresholdValues[]): number | null {
  const now = keys.find((found) => found.key === key)?.in_force ?? null
  return now?.source === 'assumed' ? now.value : null
}

/** Under "Suggestions", when there is none: what still waits in the list of the past further down is said too. */
export function nothingText(steps: number): string {
  if (steps === 0) return 'Nothing to suggest now. The app looks again every Monday.'
  return `Nothing new now. ${steps === 1 ? 'One from your past workouts is' : `${steps} from your past workouts are`} further down. The app looks again every Monday.`
}

/** Said by a first value of today, when the steps of the past have others: which to start with. Accepting it takes the
 * smaller steps off their list; a resting heart rate goes both ways, so its steps stay there. */
export function hidesText(key: ThresholdKey): string {
  const there = 'Further down, "From your past workouts" has the values of your earlier time. To have your older workouts judged by those, start there'
  return key === 'athlete.resting_hr' ? `${there}, from the top.` : `${there}: accepting this one takes them off that list.`
}

/** The days a suggested resting heart rate rests on: "9 days, Mon 2 Mar 2026 to Tue 10 Mar 2026: 49 to 52 bpm". */
export function daysText(days: ThresholdOffer['days']): string {
  const [first, last] = [days[0], days.at(-1)]
  if (first === undefined || last === undefined) return ''
  const beats = days.map(({ bpm }) => Math.round(bpm))
  const [low, high] = [Math.min(...beats), Math.max(...beats)]
  return `${days.length} days, ${formatDay(first.day)} to ${formatDay(last.day)}: ${low === high ? low : `${low} to ${high}`} bpm`
}

/** Which workouts' load accepting a resting heart rate changes, and which way. null: nothing to say (another value).
 * Which way: against the value of today, or the app's guess; a lower one gives more points for the same heart rate,
 * mostly for the easy workouts (at the threshold heart rate it makes no difference). */
export function reworksText(offer: Pick<ThresholdOffer, 'key' | 'value' | 'in_force' | 'reworks'>, keys: ThresholdValues[]): string | null {
  if (offer.reworks === null) return null
  const total = offer.reworks.reduce((sum, { workouts }) => sum + workouts, 0)
  if (total === 0) return 'No workout of that time has its load from heart rate, so no load changes now.'
  const sports = offer.reworks.map(({ sport, workouts }) => `${SPORTS[sport].label.toLowerCase()} ${workouts}`).join(', ')
  const old = offer.in_force ?? guessOf(offer.key, keys)
  const way = old === null || old === offer.value ? '' : ` The easy ones get ${offer.value < old ? 'more' : 'fewer'} points than now, the hard ones hardly change.`
  return `Accepting it works out the load of ${total === 1 ? '1 workout' : `${total} workouts`} again: the ones whose load comes from heart rate (${sports}).${way} Every other workout keeps its load.`
}

/** Why there is no suggestion for the resting heart rate yet, while files are still to be read for it. */
export function filesText(files: ThresholdOfferList['resting_hr_files']): string | null {
  switch (files) {
    case 'read': return null
    case 'reading': return 'The app is still reading your files for the resting heart rate your watch saved in them. A suggestion for it can only come after that.'
    case 'unread': return 'Some of your files are not read yet for the resting heart rate your watch saved in them, so there is no suggestion for it. The next update of the app reads them.'
  }
}

/** The number of a workout that a suggestion rests on: "best 20 minutes 300 W". */
export function evidenceText(found: ThresholdEvidence, key: ThresholdKey): string {
  if (key === 'ride.ftp') return found.best_20min_power_w === null ? '' : `best 20 minutes ${Math.round(found.best_20min_power_w)} W`
  if (key.endsWith('.max_hr')) return found.peak_5s_hr_bpm === null ? '' : `peak ${Math.round(found.peak_5s_hr_bpm)} bpm`
  if (key.endsWith('.threshold_hr')) return found.best_20min_hr_bpm === null ? '' : `best 20 minutes ${Math.round(found.best_20min_hr_bpm)} bpm`
  const speeds: [string, number | null][] = [['3', found.best_3min_speed_mps], ['5', found.best_5min_speed_mps],
    ['10', found.best_10min_speed_mps], ['20', found.best_20min_speed_mps]]
  const known = speeds.filter((item): item is [string, number] => item[1] !== null)
  return known.length === 0 ? '' : `best ${known.map(([minutes, value]) => `${minutes} min ${pace(value)}`).join(', ')}`
}
