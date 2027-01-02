// The words of the page "Health", and how what is typed there is read: pure, so a test reads them. The server worked out
// every number; here they are only written down. No word for good or bad, no advice, no goal.
import type { Health, HealthEntry, HealthKind, HealthSide } from '../api/health'
import { MONTHS, addDays, formatDay, pointsOne, type Day } from '../format/units'
import { kilograms } from './weightText'
import { hours } from './sleepText'

export type PartKey = 'activity' | 'sleep' | 'weight' | HealthSide['typed'][number]['part']

export const PART_NAMES: Record<PartKey, string> = {
  activity: 'Activity',
  sleep: 'Sleep',
  weight: 'Weight for your height',
  blood_pressure: 'Blood pressure',
  cholesterol: 'Cholesterol',
  blood_sugar: 'Blood sugar',
  smoking: 'Smoking',
  food: 'Food',
}

export const KIND_NAMES: Record<HealthKind, string> = {
  height: 'Height',
  blood_pressure: 'Blood pressure',
  cholesterol: 'Cholesterol',
  blood_sugar: 'Blood sugar',
  smoking: 'Smoking',
  food: 'Food',
}

// "Yes" always earns the point, so 7, 9 to 11, 13, 15 and 16 ask for "or less". The order is the server's (a test of the
// engine pins the number), and it is stored: a question may be worded anew, never moved. The recipe's cups are of 240 ml. No
// line ends between a number and what it counts.
export const QUESTIONS: string[] = [
  'Olive oil: 2 tablespoons a day or more, with what is in dressings and used for cooking?',
  'Green leafy vegetables: 7 portions a week or more? A portion is a cup raw (240 ml), or half a cup cooked.',
  'Other vegetables: 2 portions a day or more? A portion is half a cup (120 ml).',
  'Whole grains: 3 portions a day or more? A portion is 1 slice of bread, or three quarters of a cup (180 ml) of pasta or cereal.',
  'Berries: 2 portions a week or more? A portion is half a cup (120 ml).',
  'Other fruit: 1 portion a day or more? A portion is half a cup (120 ml).',
  'Red meat, burgers, bacon or sausage: 3 portions a week or less? A portion is 85 g.',
  'Fish or seafood that isn’t fried: 1 portion a week or more? A portion is 85 g.',
  'Chicken that isn’t fried: 5 portions a week or less? A portion is 85 g.',
  'Full-fat cheese or cream cheese: 4 portions a week or less? A portion is 28 g.',
  'Butter or cream: 5 tablespoons a week or less?',
  'Beans, lentils or tofu: 3 portions a week or more?',
  'Sweets, pastries, cookies or cake: 4 pieces a week or less?',
  'Nuts: 4 portions a week or more? A portion is 30 g.',
  'Fast food: 1 meal a week or less?',
  'Alcohol: do you drink, and at most 14 drinks a week as a man, or 7 as a woman? A drink is 150 ml of wine, 350 ml of beer or 30 ml of spirits.',
].map((question) => question.replace(/(\d) /g, '$1\u00a0'))
export const ALCOHOL = QUESTIONS.length - 1
export const ALCOHOL_NOTE = 'The recipe gives no point for not drinking. You don’t need it: 15 of 16 already gives full points.'

export function partsText(there: number): string {
  return `${there} of 8 parts ${there === 1 ? 'is' : 'are'} there. The total shows when all eight are.`
}

/** null: nothing at all is known of then, and the page says nothing of it. */
export function yearAgoText(side: HealthSide): string | null {
  if (side.parts_there === 0) return null
  return side.total === null
    ? `A year ago: no total. ${side.parts_there} of 8 parts ${side.parts_there === 1 ? 'is' : 'are'} known for ${formatDay(side.day)}.`
    : `${side.total} a year ago, on ${formatDay(side.day)}`
}

/** Points next to a part, now: "90 of 100". */
export function pointsText(points: number | null): string {
  return points === null ? 'No points yet' : `${points} of 100`
}

const list = new Intl.ListFormat('en-GB', { type: 'conjunction' })
const noYear = (day: Day) => formatDay(day).split(' ').slice(1, 3).join(' ')

/** Weeks (their Mondays) as the days they cover, those side by side as one: "21 Sept to 4 Oct and 7 Dec to 13 Dec". */
export function weeksText(mondays: Day[]): string {
  const runs: [Day, Day][] = []
  for (const monday of mondays) {
    const last = runs.at(-1)
    if (last !== undefined && addDays(last[1], 1) === monday) last[1] = addDays(monday, 6)
    else runs.push([monday, addDays(monday, 6)])
  }
  return list.format(runs.map(([from, to]) => `${noYear(from)} to ${noYear(to)}`))
}

/** What a row says: the value, the lines under it, and what is missing or wrong (`asks`), which stands out. */
export type Row = { value: string | null; lines: string[]; asks: string[] }

const WEEKS_NEEDED = 8
const NIGHTS_NEEDED = 20

export function activityRow(side: HealthSide): Row {
  const { minutes, weeks, last, unknown, waiting } = side.activity
  const lines = [`Moving time of every sport, the average of ${weeks === 12 ? 'the 12 weeks' : `${weeks} of the 12 weeks`} up to ${formatDay(last)}.`]
  const asks: string[] = []
  if (minutes === null) {
    lines.pop()
    asks.push(`${weeks} of the 12 weeks up to ${formatDay(last)} ${weeks === 1 ? 'is' : 'are'} known, and it takes ${WEEKS_NEEDED}.`)
  }
  if (unknown.length > 0 && unknown.length < 12) {
    lines.push(`Left out, because the app can’t know whether you trained: ${weeksText(unknown)}.`)
  }
  if (waiting.length > 0) lines.push(`Left out until the workouts are worked out: ${weeksText(waiting)}.`)
  return { value: minutes === null ? null : `${minutes.toLocaleString('en-GB')} ${minutes === 1 ? 'minute' : 'minutes'} a week`, lines, asks }
}

export function sleepRow(side: HealthSide): Row {
  const { minutes, nights, unreadable } = side.sleep
  const asks: string[] = []
  const counted = `${nights} ${nights === 1 ? 'night' : 'nights'} in the 84 days up to ${formatDay(side.day)}`
  if (minutes === null) asks.push(`${counted}, and it takes ${NIGHTS_NEEDED}.`)
  if (unreadable > 0) asks.push(`${unreadable === 1 ? '1 night of your mat' : `${unreadable} nights of your mat`} can’t be read, and ${unreadable === 1 ? 'isn’t' : 'aren’t'} counted. The settings say what to do.`)
  return { value: minutes === null ? null : `${hours(minutes * 60)} asleep a night`, lines: minutes === null ? [] : [`The average of ${counted}.`], asks }
}

/** `key`: the server has one (else nothing can be typed in again either). */
export function weightRow(side: HealthSide, entries: HealthEntry[], key = true): Row {
  const { state, bmi, kilograms: kg, day, unreadable } = side.weight
  const height = entries.find((entry) => entry.id === side.weight.height)?.height?.centimetres
  const lines: string[] = []
  const asks: string[] = []
  if (kg !== null && day !== null) {
    lines.push(`${kilograms(kg)}, smoothed, on ${formatDay(day)}${height === undefined ? '' : `, and a height of ${height} cm`}.`)
  }
  if (state === 'no_weight') asks.push('No weight in the last 90 days.')
  if (state === 'no_height') asks.push('Your height isn’t typed in yet.')
  if (state === 'height_unreadable') asks.push(key ? 'Your height can’t be read any more: type it in again.' : 'Your height can’t be read without the key.')
  if (unreadable > 0) asks.push(`${unreadable === 1 ? '1 weight of your scale' : `${unreadable} weights of your scale`} can’t be read, and ${unreadable === 1 ? 'isn’t' : 'aren’t'} counted. The settings say what to do.`)
  return { value: bmi === null ? null : `BMI ${bmi.toFixed(1)}`, lines, asks }
}

const CHOLESTEROL_UNIT = { mmol_l: 'mmol/l', mg_dl: 'mg/dl' } as const
const SUGAR_UNIT = { percent: '%', mmol_mol: 'mmol/mol' } as const
export const unitOfCholesterol = (unit: keyof typeof CHOLESTEROL_UNIT) => CHOLESTEROL_UNIT[unit]
export const unitOfSugar = (unit: keyof typeof SUGAR_UNIT) => SUGAR_UNIT[unit]

/** With the digits it may have: mmol/l two, mg/dl whole unless he typed more. */
function amount(value: number, unit: keyof typeof CHOLESTEROL_UNIT): string {
  return unit === 'mmol_l' ? value.toFixed(2) : String(value)
}

/** A typed value as its row and the list show it; null: it can't be read. */
export function entryText(entry: HealthEntry): string | null {
  if (!entry.readable) return null
  if (entry.height) return `${entry.height.centimetres} cm`
  if (entry.blood_pressure) return `${entry.blood_pressure.upper} / ${entry.blood_pressure.lower} mmHg`
  if (entry.cholesterol) return `Non-HDL ${amount(entry.cholesterol.non_hdl, entry.cholesterol.unit)} ${CHOLESTEROL_UNIT[entry.cholesterol.unit]}`
  if (entry.blood_sugar) {
    const { shown, unit } = entry.blood_sugar
    return `HbA1c ${unit === 'percent' ? shown.toFixed(1) : shown} ${SUGAR_UNIT[unit]}`
  }
  if (entry.smoking) {
    const { smoking, stopped_month: month, stopped_year: year } = entry.smoking
    if (smoking === 'stopped') return `Stopped in ${MONTHS[(month ?? 1) - 1]} ${year}`
    return { never: 'Never smoked', vapes: 'Vapes, or another nicotine product', smokes: 'Smokes' }[smoking]
  }
  return entry.food ? `${entry.food.answers.filter(Boolean).length} of 16` : null
}

/** No line ends between a number and its unit. */
export function unbroken(text: string): string {
  return text.replace(/(\d) (?=(?:kg|cm|h|min|mmHg|mmol|mg|%|\/)(?![a-z]))/g, '$1\u00a0').replace(/\/ (?=\d)/g, '/\u00a0')
}

/** What else was typed with it. */
export function besides(entry: HealthEntry): string | null {
  if (entry.blood_pressure?.treated) return 'with medicine for it'
  if (entry.cholesterol) {
    const { total, hdl, unit, treated } = entry.cholesterol
    const sum = total == null || hdl == null ? null : `total ${amount(total, unit)}, less HDL ${amount(hdl, unit)}`
    return [sum, treated ? 'with medicine for it' : null].filter((part) => part !== null).join(', ') || null
  }
  if (entry.blood_sugar?.diabetes) return 'with diabetes'
  return entry.smoking?.smoke_at_home ? 'somebody smokes at home' : null
}

const ASKED: readonly HealthKind[] = ['smoking', 'food'] // answers, no measurement

/** A new value never takes the place of an older one, so the button doesn't say "Change" (but for the height). */
export function buttonText(kind: HealthKind, typed: boolean): string {
  if (kind === 'height') return typed ? 'Change your height' : 'Type in your height'
  if (ASKED.includes(kind)) return typed ? 'Answer again' : 'Answer'
  return typed ? 'Type in a new one' : 'Type in'
}

export function typedRow(typed: HealthSide['typed'][number], entries: HealthEntry[], key = true): Row {
  const entry = entries.find((one) => one.id === typed.entry)
  if (entry === undefined) return { value: null, lines: [], asks: [typed.part === 'food' ? '16 questions, not answered yet.' : typed.part === 'smoking' ? 'Not answered yet.' : 'Not typed in yet.'] }
  const answer = ASKED.includes(entry.kind)
  const more = besides(entry)
  const lines = [`${answer ? 'Answered' : 'Measured'} ${formatDay(entry.day)}${more === null ? '' : `, ${more}`}.`]
  const asks: string[] = []
  if (typed.state === 'unreadable') asks.push(key ? 'It can’t be read any more: type it in again.' : 'It can’t be read without the key.')
  if (typed.state === 'ask_again') asks.push(`A year old or more. ${answer ? 'Is it still so?' : 'Is there a newer one?'} It counts until it is two years old.`)
  if (typed.state === 'too_old') asks.push('Two years old or more, so it no longer counts.')
  return { value: entryText(entry), lines, asks }
}

export function rowOf(part: PartKey, { now, entries, can_store: key }: Pick<Health, 'now' | 'entries' | 'can_store'>): Row {
  if (part === 'activity') return activityRow(now)
  if (part === 'sleep') return sleepRow(now)
  if (part === 'weight') return weightRow(now, entries, key)
  return typedRow(typedOf(part, now), entries, key)
}

function typedOf(key: PartKey, side: HealthSide): HealthSide['typed'][number] {
  const found = side.typed.find((one) => one.part === key)
  if (found === undefined) throw new Error('a part is missing')
  return found
}

export function pointsOf(key: PartKey, side: HealthSide): number | null {
  return key === 'activity' || key === 'sleep' || key === 'weight' ? side[key].points : typedOf(key, side).points
}

/** A part a year ago; null as above. */
export function yearAgoPoints(key: PartKey, side: HealthSide): string | null {
  if (side.parts_there === 0) return null
  const points = pointsOf(key, side)
  return points === null ? 'A year ago: not known' : `A year ago: ${points}`
}

/** "4.2 more than four weeks ago", worked out from the two numbers as they are shown. */
export function fitnessChange(fitness: Health['fitness']): string | null {
  const { today, four_weeks_ago: before } = fitness
  if (today === null) return null
  if (before === null) return 'No number four weeks ago.'
  const tenths = Math.round(Number(today.toFixed(1)) * 10) - Math.round(Number(before.toFixed(1)) * 10)
  return tenths === 0 ? 'The same as four weeks ago.'
    : `${pointsOne(Math.abs(tenths) / 10)} ${tenths > 0 ? 'more' : 'less'} than four weeks ago.`
}

/** What he has to know to read the number, one line each. */
export function fitnessNotes(fitness: Health['fitness']): string[] {
  if (fitness.today === null) return [fitness.pending ? 'Being worked out.' : 'No number yet: it comes once a workout is worked out.']
  return [
    ...(fitness.outdated || fitness.pending ? ['Being worked out again: the number may still change.'] : []),
    ...(fitness.building_up ? ['Still building up: the history behind it is under 126 days, too short to trust it yet.'] : []),
  ]
}

/** So many typed values can't be read, of a kind whose newest one can't; null: none, or he typed a newer one in. With an
 * older one that can be read (the old key is back, and the newer value was typed in with the other key), removing the
 * newer one is the other way out. */
export function unreadableText(entries: HealthEntry[]): string | null {
  const newest = new Map(entries.map((entry) => [entry.kind, entry.readable]))
  const hidden = entries.filter((entry) => newest.get(entry.kind) === false)
  const count = hidden.filter((entry) => !entry.readable).length
  if (count === 0) return null
  const older = new Set(hidden.filter((entry) => entry.readable).map((entry) => entry.kind))
  const one = count === 1 ? 'it' : 'them'
  const remove = older.size === 0 ? '' : new Set(hidden.map((entry) => entry.kind)).size === 1
    ? ` Or remove ${one} in the list below: the older one, which can be read, counts again then.`
    : ' Where the list below has an older one that can be read, you can also remove the newer one that can’t: the older one counts again then.'
  return `${count === 1 ? '1 value' : `${count} values`} you typed in can’t be read any more: the server has another encryption key than it had then. If you kept a copy of the old key, it can be put back: “Lost or changed key” in the app’s operations guide says how. If not, type ${one} in again.${remove}`
}

// --- what is typed -----------------------------------------------------------------------------------------------

/** null: nothing yet; undefined: not a number. A comma is a decimal point; at most two decimals. */
export function typedNumber(text: string): number | null | undefined {
  const trimmed = text.trim()
  if (trimmed === '') return null
  return /^\d{1,4}([.,]\d{1,2})?$/.test(trimmed) ? Number(trimmed.replace(',', '.')) : undefined
}

/** The same, whole. */
export function typedWhole(text: string): number | null | undefined {
  const value = typedNumber(text)
  return value == null || Number.isInteger(value) ? value : undefined
}

/** The questions without an answer: "Not answered yet: 3, 7 and 12." */
export function unansweredText(answers: (boolean | null)[]): string | null {
  const open = answers.flatMap((answer, n) => (answer === null ? [String(n + 1)] : []))
  return open.length === 0 ? null : `Not answered yet: ${list.format(open)}.`
}

/** The server's refusal at the field it is about, in the page's words. `unit`: the one chosen in the form. */
export function refusedText(code: string, field: string, unit: string | null): string {
  if (code === 'value_out_of_range') {
    const ranges: Record<string, string> = {
      centimetres: 'A height from 100 to 250 cm.',
      upper: 'A number from 60 to 300.',
      lower: 'A number from 30 to 200.',
      total: unit === 'mg_dl' ? 'In mg/dl, a number from 40 to 1,200.' : 'In mmol/l, a number from 1 to 30.',
      hdl: unit === 'mg_dl' ? 'In mg/dl, a number from 4 to 400.' : 'In mmol/l, a number from 0.1 to 10.',
      non_hdl: unit === 'mg_dl' ? 'In mg/dl, a number from 12 to 1,200.' : 'In mmol/l, a number from 0.3 to 30.',
      value: unit === 'mmol_mol' ? 'In mmol/mol, a whole number from 19 to 200.' : 'In percent, a number from 3 to 18.',
    }
    return ranges[field] ?? 'A number in the usual range.'
  }
  const said: Record<string, string> = {
    value_not_whole: 'In mmol/mol, a whole number from 19 to 200.',
    lower_not_under_upper: 'The lower number has to be under the upper one.',
    hdl_not_under_total: 'The HDL has to be under the total.',
    total_and_hdl_or_non_hdl: 'The total and the HDL, both.',
    stopped_refused: 'A month up to the day of this answer, from 1900 on.',
    day_refused: 'A day up to today, from 1970 on.',
    answers_refused: 'A yes or a no for each of the 16.',
  }
  return said[code] ?? 'This can’t be stored.'
}

/** The server refused something that isn't on the form (`shown`: the fields that are, next to the day): said above Save, so
 * that a save never stops without a word. null: it is said at its field. */
export function unsaidText(detail: readonly { loc: readonly (string | number)[]; type: string }[] | undefined, shown: readonly string[], unit: string | null): string | null {
  const first = detail?.[0]
  if (first === undefined) return refusedText('', '', unit)
  const field = String(first.loc.at(-1))
  return field === 'day' || shown.includes(field) ? null : refusedText(first.type, field, unit)
}

export const PROBLEMS: Record<string, string> = {
  no_storage_key: 'Not stored: the server has no encryption key',
  not_found: 'It is no longer there',
}
