// The words of the explored squares: the line over the map, a tapped square, and a workout's own line. The server
// counts; the words are made here, once.
import type { Explored } from './api/explored'
import { SPORTS, type Sport } from './sport'

const number = (n: number) => n.toLocaleString('en-GB')
const squares = (n: number) => `${number(n)} ${n === 1 ? 'square' : 'squares'}`

/** The filter's name first, as on the lines (filterText.ts): "Only Run: ", or nothing. */
function only(sport: Sport | null): string {
  return sport === null ? '' : `Only ${SPORTS[sport].label}: `
}

/** "412 squares, 38 of them new in 2026. Largest block: 7 x 7." While older workouts are still being worked out
 * (`pending`) only how many there are so far: a new one may turn out to be an old one. */
export function squaresText({ total, new: fresh, block, year, sport, pending }: Pick<Explored, 'total' | 'new' | 'block' | 'year' | 'sport' | 'pending'>): string {
  const filter = only(sport)
  if (pending) return `${filter}${total === 0 ? `${filter === '' ? 'No' : 'no'} squares` : squares(total)} so far.`
  if (total === 0) return `${filter}${filter === '' ? 'No' : 'no'} squares ${year === null ? 'yet' : `in ${year}`}.`
  let found = squares(total)
  if (year !== null && fresh !== null) {
    if (total === 1) found += fresh === 1 ? `, new in ${year}` : `, not a new one in ${year}`
    else found += `, ${fresh === 0 ? 'none' : fresh === total ? 'all' : number(fresh)} of them new in ${year}`
  }
  return `${filter}${found}. Largest block: ${block} x ${block}.`
}

/** What a tapped square's words are about, over them: with a sport chosen its first visit is that sport's. */
export function sportText(sport: Sport | null): string | null {
  return sport === null ? null : `Only ${SPORTS[sport].label}`
}

/** Whether some workouts aren't in the answer: one of them may have been in a square before the first we know of. */
export function soFar({ pending, missing }: Pick<Explored, 'pending' | 'missing'>): boolean {
  return pending || missing
}

/** "First visit:", or "First visit so far:" while some workouts aren't in the answer. */
export function visitText(which: 'First' | 'Newest', soFar: boolean): string {
  return `${which} visit${soFar ? ' so far' : ''}:`
}

/** How many passed a square: "12 workouts passed here, 4 of them in 2026." */
export function passedText({ workouts, inYear, year, soFar }: { workouts: number; inYear: number; year: number | null; soFar: boolean }): string {
  const found = `${number(workouts)} ${workouts === 1 ? 'workout' : 'workouts'} passed here${soFar ? ' so far' : ''}`
  if (year === null || workouts === 1) return `${found}.`
  return `${found}, ${inYear === workouts ? 'all' : number(inYear)} of them in ${year}.`
}

/** A square without a visit on this map. Capped: it may have one that the map left out. */
export function notVisitedText({ year, capped, pending, missing }: Pick<Explored, 'year' | 'capped' | 'pending' | 'missing'>): string {
  if (capped) return 'Nothing to show here: this map holds only the squares visited last.'
  if (soFar({ pending, missing })) return `No workout ${year === null ? '' : `of ${year} `}found in this square so far.`
  return `No workout was in this square ${year === null ? 'yet' : `in ${year}`}.`
}

/** A workout's line, before the link to the map: "5 new squares". Null: nothing to say. */
export function newSquaresText(count: number | null): string | null {
  return count === null || count === 0 ? null : `${number(count)} new ${count === 1 ? 'square' : 'squares'}`
}
