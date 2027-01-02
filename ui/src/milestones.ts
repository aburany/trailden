// How the milestones read (the records page; the server's `GET records/milestones`): a step ("2,500 km", "8,849 m,
// the height of Everest"), what is missing to the next one, the Eddington number in one plain sentence, a best month
// next to this one, and which of a sport's rows are worth showing. The server sends fixed codes and numbers with
// their unit; the words are made here, once. No forecast, no praise.
import type { components } from './api/openapi'
import { duration, formatMonth, km, metres } from './format/units'
import type { Sport } from './sport'

export type SportMilestones = components['schemas']['SportMilestones']
export type MilestoneLadder = components['schemas']['MilestoneLadder']
export type MilestoneStep = components['schemas']['MilestoneStep']
export type MilestoneMeasure = components['schemas']['MilestoneMeasure']
export type MilestoneName = components['schemas']['MilestoneName']
export type EddingtonNumber = components['schemas']['EddingtonNumber']
export type BestPeriods = components['schemas']['BestPeriods']

/** What a measure is called: typed by the contract's enum, so a new one without a word is a compile error. */
export const MEASURES: Record<MilestoneMeasure, string> = {
  workouts: 'Workouts',
  distance: 'Distance',
  climb: 'Climb',
  moving_time: 'Moving time',
  squares: 'Explored squares',
}

const NAMES: Record<MilestoneName, string> = { everest: 'the height of Everest' }

const whole = new Intl.NumberFormat('en-GB', { maximumFractionDigits: 0 })

/** A round number in its measure's unit: "1,000", "2,500 km", "10,000 m", "250 h"; a named one with its name. */
export function goalText(measure: MilestoneMeasure, goal: number, name: MilestoneName | null): string {
  const text = measure === 'workouts' || measure === 'squares' ? whole.format(goal)
    : measure === 'distance' ? km(goal, 0)
      : measure === 'climb' ? metres(goal) : `${whole.format(goal / 3600)} h`
  return name === null ? text : `${text}, ${NAMES[name]}`
}

/** A step as something done: "1,000 workouts", "2,500 km", "8,849 m climbed, the height of Everest", "250 h of moving
 * time", "500 squares explored". */
export function reachedText(measure: MilestoneMeasure, goal: number, name: MilestoneName | null): string {
  const what = { workouts: ' workouts', distance: '', climb: ' climbed', moving_time: ' of moving time', squares: ' squares explored' }[measure]
  return `${goalText(measure, goal, null)}${what}${name === null ? '' : `, ${NAMES[name]}`}`
}

/** What is missing to the next step: "7" (of workouts), "312.4 km" (under a kilometre in metres), "449 m", "12 h" (under
 * an hour in minutes). Never 0: a step that isn't reached has something missing, so it is rounded up. */
export function missingText(measure: MilestoneMeasure, missing: number): string {
  if (measure === 'workouts' || measure === 'squares') return whole.format(missing)
  if (measure === 'distance' && missing >= 1000) return km(Math.ceil(missing / 100) * 100, 1)
  if (measure === 'distance' || measure === 'climb') return metres(Math.ceil(missing))
  return missing < 3600 ? `${Math.ceil(missing / 60)} min` : `${whole.format(Math.ceil(missing / 3600))} h`
}

/** "Next: 5,000 km, 1,312.4 km to go", "Next: 2,500 workouts, 768 to go", or null at the ladder's end. */
export function nextText(ladder: MilestoneLadder): string | null {
  if (ladder.next === null) return null
  const { goal, name, missing } = ladder.next
  const unit = ladder.measure === 'workouts' ? ' workouts' : ''
  return `Next: ${goalText(ladder.measure, goal, name)}${unit}, ${missingText(ladder.measure, missing)} to go`
}

/** So many units of an Eddington number: "42 km", a swim's "2,300 m". */
function units(count: number, unitM: number): string {
  return unitM >= 1000 ? km(count * unitM, 0) : metres(count * unitM)
}

/** The Eddington number in words: "41 days with at least 41 km each. 3 more days of 42 km or more make it 42." */
export function eddingtonText(found: EddingtonNumber): string {
  const { number, unit_m, days_missing } = found
  const more = days_missing === 1 ? 'One more day' : `${days_missing} more days`
  return `${number} days with at least ${units(number, unit_m)} each. `
    + `${more} of ${units(number + 1, unit_m)} or more ${days_missing === 1 ? 'makes' : 'make'} it ${number + 1}.`
}

function amount(measure: MilestoneMeasure, value: number): string {
  return measure === 'distance' ? km(value, 1) : duration(value)
}

/** A sport's best month or year, and this one next to it: `{ when: "June 2024", value: "312.4 km", now: "This month:
 * 41.0 km" }`; `now` says so when the best one is this one, or when nothing is in this one yet. */
export function bestText(best: BestPeriods, period: 'month' | 'year'): { when: string; value: string; now: string } {
  const [top, current] = period === 'month' ? [best.month, best.this_month] : [best.year, best.this_year]
  const now = top.first_day === current.first_day ? `It is this ${period}`
    : `This ${period}: ${current.value === 0 ? 'nothing yet' : amount(best.measure, current.value)}`
  return {
    when: period === 'month' ? formatMonth(top.first_day.slice(0, 7)) : top.first_day.slice(0, 4),
    value: amount(best.measure, top.value),
    now,
  }
}

/** What a sport's part shows. A sport with few workouts shows little: until it has reached a first step only how far
 * it is (`waiting`); a measure without a step stays away beside the ones that have some, and so does an Eddington
 * number of 0 or 1. */
export function shownOf(found: SportMilestones): {
  ladders: MilestoneLadder[]
  waiting: MilestoneLadder | null
  eddington: EddingtonNumber | null
  best: BestPeriods | null
} {
  const ladders = found.ladders.filter((ladder) => ladder.steps.length > 0)
  if (ladders.length === 0) {
    return { ladders, waiting: found.ladders.find((ladder) => ladder.measure === 'workouts') ?? null, eddington: null, best: null }
  }
  return {
    ladders,
    waiting: null,
    eddington: found.eddington !== null && found.eddington.number >= 2 ? found.eddington : null,
    best: found.best,
  }
}

/** The parts shown under a sport (null: all sports, the sum of them first). */
export function milestonesOf(sports: SportMilestones[], sport: Sport | null): SportMilestones[] {
  return sport === null ? sports : sports.filter((one) => one.sport === sport)
}
