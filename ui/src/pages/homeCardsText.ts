// The words and numbers of Home's cards and of the suggestion about them: pure, so a test reads them. More and less, never
// better or worse.
import type { HomeCardKey, HomeSportCard, HomeSuggestion, HomeWeightCard } from '../api/home'
import type { Stat } from '../blocks/stats'
import type { SleepLast, SleepNow } from '../api/sleep'
import { NONE, duration, formatDay, km, type Day } from '../format/units'
import { SPORTS, type Sport } from '../sport'
import { plural } from './homeText'
import { comparedText, fromTo, hours, nightName, situationText, times } from './sleepText'
import { kilograms } from './weightText'

export const CARDS_ON_HOME = 'Cards on Home'

type SportKey = Exclude<HomeCardKey, 'weight' | 'sleep'>

/** The cards of what he measures: how each is said in a sentence. */
const MEASURED = {
  weight: { name: 'Weight', none: 'weight', have: 'You have a weight for', of: 'days' },
  sleep: { name: 'Sleep', none: 'night', have: 'You slept on the mat in', of: 'nights' },
} as const

function isMeasured(key: HomeCardKey): key is keyof typeof MEASURED {
  return Object.hasOwn(MEASURED, key)
}

/** How a sport is said in a sentence: "You swam", "Show swimming", "No swim", "All swims". */
const WORDS: Record<SportKey, { did: string; doing: string; none: string; many: string }> = {
  ride: { did: 'rode', doing: 'riding', none: 'ride', many: 'rides' },
  run: { did: 'ran', doing: 'running', none: 'run', many: 'runs' },
  swim: { did: 'swam', doing: 'swimming', none: 'swim', many: 'swims' },
  walk_hike: { did: 'walked or hiked', doing: 'walks and hikes', none: 'walk or hike', many: 'walks and hikes' },
  ski: { did: 'skied', doing: 'skiing', none: 'skiing', many: 'skiing' },
  row: { did: 'rowed', doing: 'rowing', none: 'rowing', many: 'rowing' },
  multisport: { did: 'did multisport', doing: 'multisport', none: 'multisport', many: 'multisport' },
  strength: { did: 'did strength training', doing: 'strength training', none: 'strength training', many: 'strength training' },
}

/** A card's name: on the card, and at its switch. */
export function cardName(key: HomeCardKey): string {
  return isMeasured(key) ? MEASURED[key].name : SPORTS[key].label
}

/** The link to the sport's list. */
export function allOf(sport: Sport): string {
  return sport === 'other' ? 'All workouts' : `All ${WORDS[sport].many}`
}

/** The suggestion as a sentence and its question. */
export function suggestionText({ key, show, count, of_weeks: weeks }: HomeSuggestion): string {
  if (!show) return `No ${isMeasured(key) ? MEASURED[key].none : WORDS[key].none} for ${weeks} weeks. Hide its card?`
  if (isMeasured(key)) return `${MEASURED[key].have} ${count} ${MEASURED[key].of} of the last ${weeks} weeks. Show your ${key} on Home?`
  const { did, doing } = WORDS[key]
  return `You ${did} in ${count === weeks ? 'each' : count} of the last ${weeks} weeks. Show ${doing} on Home?`
}

/** What stands in the suggestion's place once he answered. */
export function answeredText(key: HomeCardKey, say: 'show' | 'hide' | 'not-now'): string {
  if (say === 'not-now') return 'Not now. This isn’t asked again for 90 days.'
  return say === 'hide' ? `${cardName(key)}: its card is hidden. “${CARDS_ON_HOME}” brings it back.` : 'Its card comes when Home is refreshed.'
}

/** A sport's sum as its card counts it: "12.3 km", or its moving time. */
export function amount(card: Pick<HomeSportCard, 'measure'>, sums: { distance_m: number; moving_s: number }): string {
  return card.measure === 'distance' ? km(sums.distance_m, 1) : duration(sums.moving_s)
}

/** A day without its weekday: "30 Apr 2026", and without its year where that stands beside it: "30 Apr". */
const plainDay = (day: Day) => formatDay(day).split(' ').slice(1).join(' ')
const dayOfYear = (day: Day) => plainDay(day).split(' ').slice(0, 2).join(' ')

/** This year so far, next to last year up to the same day. */
export function yearStats(card: HomeSportCard): Stat[] {
  const cell = (key: string, name: string, year: HomeSportCard['this_year']): Stat => ({
    key, name, value: year.workouts === 0 ? NONE : amount(card, year),
    note: year.workouts === 0 ? 'no workouts' : plural(year.workouts, 'workout'),
  })
  const { this_year: now, last_year: then } = card
  return [cell('this-year', String(now.year), now), cell('last-year', `${then.year}, to ${dayOfYear(then.through)}`, then)]
}

/** A week's bar: how high (0 to 100, of the highest week), and what it says. A week with a workout is never without a
 * bar, whatever its workouts measured. */
export type WeekBar = { start: Day; height: number; words: string }

export function weekBars(card: HomeSportCard): WeekBar[] {
  const size = (week: HomeSportCard['weeks'][number]) => card.measure === 'distance' ? week.distance_m : week.moving_s
  const highest = Math.max(...card.weeks.map(size))
  return card.weeks.map((week, i) => {
    const which = i === card.weeks.length - 1 ? 'This week' : `Week of ${formatDay(week.start)}`
    const done = week.workouts > week.pending ? [amount(card, week)] : []
    const waits = week.pending > 0 ? [`${week.pending} still being worked out`] : []
    return {
      start: week.start,
      height: week.workouts === 0 ? 0 : highest > 0 ? Math.max(4, Math.round((100 * size(week)) / highest)) : 4,
      words: `${which}: ${week.workouts === 0 ? 'none' : [...done, plural(week.workouts, 'workout'), ...waits].join(', ')}`,
    }
  })
}

/** Under the bars: how many weeks, and how much the highest is (the scale of them all). */
export function barsText(card: HomeSportCard): string {
  const top = {
    distance_m: Math.max(...card.weeks.map((week) => week.distance_m)), moving_s: Math.max(...card.weeks.map((week) => week.moving_s)),
  }
  const some = card.measure === 'distance' ? top.distance_m > 0 : top.moving_s > 0
  return `${card.weeks.length} weeks${some ? `, at most ${amount(card, top)} a week` : ''}`
}

/** What of the bars is not there yet, or null. */
export function cardPending(card: HomeSportCard): string | null {
  const count = card.weeks.reduce((sum, week) => sum + week.pending, 0)
  return count === 0 ? null : `${plural(count, 'workout')} ${count === 1 ? 'is' : 'are'} still being worked out and not in the numbers yet.`
}

/** The last weight, and how much the smoothed one changed since 4 and 12 weeks before it: days with their year, unless it
 * is the last weight's, which stands beside them. */
export function weightStats(card: HomeWeightCard): Stat[] {
  const change = (key: string, name: string, found: HomeWeightCard['four_weeks']): Stat => {
    if (found === null) return { key, name, value: NONE, note: 'no weight then' }
    const size = Math.abs(found.kilograms).toFixed(1)
    const sign = size === '0.0' ? '' : found.kilograms > 0 ? '+' : '−'
    return { key, name, value: `${sign}${size} kg`, note: `since ${found.since.slice(0, 4) === card.day.slice(0, 4) ? dayOfYear(found.since) : plainDay(found.since)}` }
  }
  return [
    { key: 'last-weight', name: 'Last', value: kilograms(card.kilograms), note: plainDay(card.day) },
    change('four-weeks', '4 weeks', card.four_weeks),
    change('twelve-weeks', '12 weeks', card.twelve_weeks),
  ]
}

/** The last night there is: how long, and from when to when, each next to the usual. */
export function sleepStats(last: SleepLast): Stat[] {
  const { night } = last.day
  if (night === null) return []
  const { began, ended } = times(last, night)
  const asleep = comparedText('length', night.asleep_s, last.usual.asleep_s)
  const short = (said: string | null) => said?.replace(' than usual', '')
  const both = began.compared === null || ended.compared === null ? null
    : began.compared === ended.compared ? (began.compared === 'as usual' ? 'as usual' : `both ${short(began.compared)} than usual`)
      : `began ${short(began.compared)}, ended ${short(ended.compared)}`
  return [
    { key: 'asleep', name: 'Asleep', value: hours(night.asleep_s), ...(asleep === null ? {} : { note: asleep }) },
    { key: 'times', name: 'From and to', value: fromTo(night).replace(' to ', '–'), ...(both === null ? {} : { note: both }) },
  ]
}

/** Which night the card shows, and what is so with last night when it isn't here. */
export function sleepCardText(last: SleepLast, now: SleepNow, today: Day): string {
  const which = nightName(last.day.day, today)
  if (now.situation === 'here') return `${which}.`
  if (now.situation === 'waiting') return `${which}. ${now.running ? 'Asking Withings for last night…' : 'Last night isn’t here yet.'}`
  return `${which}. ${situationText(now, true) ?? ''}`.trim()
}
