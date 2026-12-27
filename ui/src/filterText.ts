// The words for a count behind a filter. A filtered number alone reads as all there is: "22 workouts in all years" with
// one sport chosen looked as if years of workouts were missing. So a filter is named first, with how many there are.
import { SPORTS, type Sport } from './sport'

const number = (n: number) => n.toLocaleString('en-GB')

/** The heatmap's count of the lines it shows: `when` is "all years" or a year, `all` counts every sport's. */
export function linesText({ shown, all, sport, when }: { shown: number; all: number; sport: Sport | null; when: string }): string {
  const workouts = (n: number) => `${number(n)} ${n === 1 ? 'workout' : 'workouts'}`
  if (all === 0) return `No outdoor workout with a line ${when === 'all years' ? 'yet' : `in ${when}`}.`
  if (sport === null) return `${workouts(all)} in ${when}.`
  return `Only ${SPORTS[sport].label}: ${number(shown)} of ${workouts(all)} in ${when}.`
}

/** The list's count. `all`: every workout there is, null while that isn't known. */
export function listText({ total, all, sport, year, name }: {
  total: number; all: number | null; sport: Sport | null; year: number | null; name: string
}): string {
  const only = [
    sport === null ? null : SPORTS[sport].label,
    year === null ? null : String(year),
    name === '' ? null : `named “${name}”`,
  ].filter((part) => part !== null)
  if (only.length === 0) return `${number(total)} in all, newest first.`
  return `Only ${only.join(', ')}: ${number(total)}${all === null ? '' : ` of ${number(all)}`}${total === 0 ? '' : ', newest first'}.`
}
