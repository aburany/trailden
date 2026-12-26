// The edit form's own rules, apart from its markup (WorkoutEdit.tsx) so a test can read them: how the RPE as
// typed is sent, which refusals show under a field, and the words for the server's codes.
import { ApiError } from '../api/client'

export type FieldName = 'name' | 'sport_override' | 'rpe'
export const NAME_MAX = 300 // api/schemas.py, WORKOUT_NAME_MAX

// What a refusal's rule means, per field (the API's codes: pydantic's, or the endpoint's).
export const MESSAGES: Record<string, string> = {
  string_too_long: `At most ${NAME_MAX} characters.`,
  string_pattern_mismatch: 'One line of text: no line breaks, control characters or direction marks.',
  string_type: 'A name is text.',
  greater_than: 'A rating above 0.',
  less_than_equal: 'A rating of at most 10.',
  float_parsing: 'A number, such as 6 or 7.5.',
  float_type: 'A number, such as 6 or 7.5.',
  finite_number: 'A number, such as 6 or 7.5.',
  enum: 'One of the sports in the list.',
  edit_refused: 'The load can\'t be worked out for this sport.',
  missing: 'Needed.',
}

// A refusal of the whole save (no field to show it under): what to say, by the API's code.
export const SAVE_PROBLEMS: Record<string, string> = {
  busy: 'The app is working out this athlete\'s numbers right now, so nothing was saved. Try again in a moment.',
  streams_missing: 'The workout\'s recorded streams are gone, so its numbers can\'t be worked out again: nothing was saved.',
  streams_unreadable: 'The workout\'s recorded streams can\'t be read, so its numbers can\'t be worked out again: nothing was saved.',
  no_source: 'The workout\'s file is gone, so its numbers can\'t be worked out again: nothing was saved.',
}

/** What an empty field gives: its words, and what shows in the empty field itself. */
export type Hint = { placeholder: string | undefined; text: string }

/** An empty name (page fixes, S2): the title the workout came with when it has one, shown in the empty field, and
 * in the words while his own name fills the field; without one, the sport's own name. */
export function nameHint(found: { source_name: string; edit: { name: string } }): Hint {
  const title = found.source_name
  if (title === '') return { placeholder: undefined, text: 'Empty: the sport\'s own name.' }
  return { placeholder: title, text: `Empty: the title it came with${found.edit.name === '' ? '' : `, “${title}”`}.` }
}

/** An empty rating (page fixes, S3): the list's rating for a workout entered by hand that has one, and its load
 * comes from it whatever the sport; else no rating. From a file, only a strength session's load asks for it. */
export function ratingHint(found: { workout: { has_file: boolean }; as_recorded: { perceived_exertion: number | null } }): Hint {
  const listed = found.as_recorded.perceived_exertion
  if (found.workout.has_file) {
    return { placeholder: undefined,
      text: 'Empty: no rating. Only a strength session\'s load comes from it, and without one from the time alone.' }
  }
  if (listed === null) return { placeholder: undefined, text: 'Empty: no rating. The load then comes from the time alone.' }
  return { placeholder: String(listed), text: `Empty: the list's rating, ${listed}. The load comes from it.` }
}

const DECIMAL_COMMA = /^[0-9]+,[0-9]+$/

export function rpeText(value: number | null): string {
  return value === null ? '' : String(value)
}

/** The RPE as typed: empty is none, a number is that number ("7,5" too: a decimal comma is 7.5), anything else
 * goes as text (the server says no: it takes a JSON number only). */
export function rpeOf(text: string): number | string | null {
  const trimmed = text.trim()
  if (trimmed === '') return null
  const value = Number(DECIMAL_COMMA.test(trimmed) ? trimmed.replace(',', '.') : trimmed)
  return Number.isFinite(value) ? value : trimmed
}

/** The refusals that name one of the form's fields (a 422's `loc`: `body`, then the field), by field. */
export function fieldErrors(error: unknown): Partial<Record<FieldName, string>> {
  if (!(error instanceof ApiError)) return {}
  const out: Partial<Record<FieldName, string>> = {}
  for (const item of error.detail) {
    const name = item.loc[1]
    if (name === 'name' || name === 'sport_override' || name === 'rpe') out[name] = item.type
  }
  return out
}

/** Whether a failed save is shown as a problem of the whole form: anything but a refusal that names a field
 * (a 422 with no field in its `loc`, such as a field the form doesn't have, is one too: else it would show
 * nothing at all). */
export function isFormProblem(error: unknown): boolean {
  if (error === null || error === undefined) return false
  return Object.keys(fieldErrors(error)).length === 0
}

/** The words for a refusal of the whole save, or null: the page's general problem (`Problem`) says it. */
export function saveProblemText(error: unknown): string | null {
  return error instanceof ApiError ? SAVE_PROBLEMS[error.code] ?? null : null
}
