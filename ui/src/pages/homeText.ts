// Home's words and numbers, pure (tested without a page): this week next to the usual one, how much better a new
// record is, and the notes that need him.
import type { HomeAnswer, HomeRecord, HomeWeek } from '../api/home'
import type { Stat } from '../blocks/stats'
import { duration, km, metres, points, weekday } from '../format/units'
import { SPORTS } from '../sport'

export function plural(count: number, one: string, many = `${one}s`): string {
  return `${count.toLocaleString('en-GB')} ${count === 1 ? one : many}`
}

/** What "usually" is, or why there is none yet. */
export function usualText(week: HomeWeek): string {
  if (week.usual === null) {
    return `Your usual week shows here once there are ${week.weeks_needed} full weeks of workouts to work it out from`
      + (week.weeks === 0 ? '.' : ` (${week.weeks} so far).`)
  }
  const days = weekday(week.through) === 'Sunday' ? 'whole weeks' : `weeks, each counted up to ${weekday(week.through)}`
  return `“Usually” is the middle value of your last ${week.weeks} ${days}. Weeks off count as 0.`
}

/** This week's cells: moving time, each sport's distance, load and workouts, each with its usual number under it. The
 * digits are the calendar's. */
export function weekStats(week: HomeWeek): Stat[] {
  const { usual } = week
  const cell = (key: string, name: string, value: string, usually: string | null): Stat => ({
    key, name, value, ...(usually === null ? {} : { note: `usually ${usually}` }),
  })
  return [
    cell('time', 'Moving time', duration(week.moving_s), usual && duration(usual.moving_s)),
    ...week.sports.map((s) => cell(`distance-${s.sport}`, SPORTS[s.sport].label, km(s.distance_m, 1),
      s.usual_distance_m === null ? null : s.usual_distance_m > 0 ? km(s.usual_distance_m, 1) : 'none')),
    cell('load', 'Load', points(week.load_points), usual && points(usual.load_points)),
    cell('workouts', 'Workouts', String(week.workouts), usual && usual.workouts.toLocaleString('en-GB')),
  ]
}

/** What of the week's numbers is not there yet, or null. */
export function weekPending(week: HomeWeek): string | null {
  const said: string[] = []
  if (week.pending > 0) {
    said.push(week.pending === week.workouts
      ? `${week.pending === 1 ? 'This week’s workout is' : 'This week’s workouts are'} still being worked out: the numbers come then.`
      : `${plural(week.pending, 'workout')} of this week ${week.pending === 1 ? 'is' : 'are'} still being worked out and not in the numbers yet.`)
  }
  if (week.usual !== null && week.usual.pending > 0) {
    said.push(`The usual numbers may still rise: ${plural(week.usual.pending, 'workout')} of those weeks ${week.usual.pending === 1 ? 'is' : 'are'} still being worked out.`)
  }
  return said.length === 0 ? null : said.join(' ')
}

/** The workouts of this week he marked "Not training", which its numbers leave out, or null. */
export function weekNotTraining({ not_training: count }: Pick<HomeWeek, 'not_training'>): string | null {
  return count === 0 ? null : `${plural(count, 'workout')} marked “Not training” ${count === 1 ? 'is' : 'are'} not in these numbers.`
}

/** How much better a record is than the one before it, from the numbers as they are shown (so 25:10 to 24:58 is
 * 12 s): "0:12 faster than before". The first of its list, and two that can't be compared, say so. */
export function betterText(record: HomeRecord): string {
  const { effort, unit, compared_value: now, compared_before: before } = record
  if (record.before_value === null) return 'your first'
  if (now === null || before === null) return 'a new best (its clock can’t be compared with the one before)'
  // A swim timed two ways is compared on the race clock: said, because it is not the number shown first.
  const clock = unit === 's' && now !== record.value ? ' on the race clock' : ''
  if (unit === 'W') return by(Math.round(now) - Math.round(before), (n) => `${n} W more`)
  if (unit === 'm') {
    return effort === 'most:climb'
      ? by(Math.round(now) - Math.round(before), (n) => `${metres(n)} more`)
      : by(Math.round(now / 10) - Math.round(before / 10), (n) => `${km(n * 10)} longer`)
  }
  if (unit === 's' && effort.startsWith('longest:')) {
    return by(Math.round(now) - Math.round(before), (n) => `${duration(n)} longer`)
  }
  if (unit === 's') return by(Math.round(before) - Math.round(now), (n) => `${duration(n)} faster`) + clock
  const per = effort.split(':')[1] === 'swim_speed' ? 100 : 1000
  return by(Math.round(per / before) - Math.round(per / now), (n) => `${duration(n)} ${per === 100 ? '/100 m' : '/km'} faster`)
}

/** Under a workout's most telling record: how much better, and how many more records it holds. */
export function recordText(best: HomeRecord, others: number): string {
  return betterText(best) + (others === 0 ? '' : `, and ${plural(others, 'more record')}`)
}

function by(difference: number, words: (n: number) => string): string {
  return difference > 0 ? `${words(difference)} than before` : 'a hair better than before'
}

/** The streak of weeks as a sentence. */
export function streakText({ streak_weeks: streak, this_week_counts: counts }: Pick<HomeAnswer, 'streak_weeks' | 'this_week_counts'>): string {
  if (streak.length === 0) return 'No streak right now: a workout of 10 minutes starts one.'
  return `${plural(streak.length, 'week')} in a row with a workout.${counts ? '' : ' This week doesn’t count yet.'}`
}

/** Something that needs him: a link of a few words (one line on a phone, next to its badge). */
export type HomeNote = { key: string; text: string; href: string }

/** The notes that come with the page's answer, in the order shown. A part of the app adds its own by one more entry
 * (null: nothing to say); what it needs must be in `GET home`, or the page would move when it comes. */
export function homeNotes({ recordsToCheck, syncFailing, withingsFailing }: { recordsToCheck: number; syncFailing: boolean; withingsFailing: boolean }): HomeNote[] {
  const found: (HomeNote | null)[] = [
    syncFailing ? { key: 'garmin-sync', href: '/settings', text: 'The Garmin sync doesn’t work' } : null,
    withingsFailing ? { key: 'withings', href: '/settings', text: 'Withings doesn’t work' } : null,
    recordsToCheck === 0 ? null : {
      key: 'records-check', href: '/records#check', text: `Records of ${plural(recordsToCheck, 'workout')}`,
    },
  ]
  return found.filter((note) => note !== null)
}

/** The one note that comes after the page: the threshold suggestions, in the place kept for it. */
export function lateNote(openOffers: number): HomeNote | null {
  return openOffers === 0 ? null : {
    key: 'threshold-offers', href: '/thresholds', text: plural(openOffers, 'threshold suggestion'),
  }
}
