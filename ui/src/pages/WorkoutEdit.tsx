// The edit form of a workout (step 7b): its name, its sport, and the rating of the session (RPE, CR-10), saved
// with `PUT /api/v1/workouts/<id>/edit` (the CSRF token, by the fetch wrapper). The first text the athlete types
// that the app stores: shown as text everywhere (React never makes markup of it). The server checks every field
// (`noValidate`: the browser's own checks would hide the server's codes); a refusal shows under its field. After
// a save the page shows the new numbers at once, and that the records and fitness are being worked out again
// (the freshness notice). No delete button (design review, S12).
import { PencilSquareIcon } from '@heroicons/react/16/solid'
import { useState, type FormEvent } from 'react'
import { ApiError } from '../api/client'
import { useSaveWorkoutEdit, type WorkoutDetail, type WorkoutEditIn } from '../api/workout'
import { Button } from '../catalyst/button'
import { Dialog, DialogActions, DialogBody, DialogDescription, DialogTitle } from '../catalyst/dialog'
import { Description, ErrorMessage, Field, FieldGroup, Label } from '../catalyst/fieldset'
import { Input } from '../catalyst/input'
import { Select } from '../catalyst/select'
import { SPORTS, type Sport } from '../sport'
import { Problem } from './Problem'

type FieldName = 'name' | 'sport_override' | 'rpe'
const NAME_MAX = 300 // api/schemas.py, WORKOUT_NAME_MAX

// What a refusal's rule means, per field (the API's codes: pydantic's, or the endpoint's).
const MESSAGES: Record<string, string> = {
  string_too_long: `At most ${NAME_MAX} characters.`,
  string_pattern_mismatch: 'One line of text: no line breaks or control characters.',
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

function rpeText(value: number | null): string {
  return value === null ? '' : String(value)
}

/** The RPE as typed: empty is none, a number is that number, anything else goes as text (the server says no). */
function rpeOf(text: string): number | string | null {
  const trimmed = text.trim()
  if (trimmed === '') return null
  const value = Number(trimmed)
  return Number.isFinite(value) ? value : trimmed
}

function fieldErrors(error: unknown): Partial<Record<FieldName, string>> {
  if (!(error instanceof ApiError)) return {}
  const out: Partial<Record<FieldName, string>> = {}
  for (const item of error.detail) {
    const name = item.loc[1]
    if (name === 'name' || name === 'sport_override' || name === 'rpe') out[name] = item.type
  }
  return out
}

export function WorkoutEdit({ found }: { found: WorkoutDetail }) {
  const id = found.workout.id
  const save = useSaveWorkoutEdit(id)
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('')
  const [sport, setSport] = useState('')
  const [rpe, setRpe] = useState('')
  const fileSport = found.as_recorded.sport

  const start = () => {
    setName(found.edit.name)
    setSport(found.edit.sport_override ?? '')
    setRpe(rpeText(found.edit.rpe))
    save.reset()
    setOpen(true)
  }
  const submit = (event: FormEvent) => {
    event.preventDefault()
    const edit = { name, sport_override: sport === '' ? null : (sport as Sport), rpe: rpeOf(rpe) }
    // A text in the RPE is sent as it is: the server's refusal says what is wrong with it.
    save.mutate(edit as unknown as WorkoutEditIn, { onSuccess: () => setOpen(false) })
  }
  const errors = fieldErrors(save.error)
  const other = save.isError && !(save.error instanceof ApiError && save.error.status === 422)
  const shown = (field: FieldName) => errors[field] !== undefined && (
    <ErrorMessage data-error-code={errors[field]}>{MESSAGES[errors[field] ?? ''] ?? 'Not taken.'} ({errors[field]})</ErrorMessage>
  )
  const sports = Object.keys(SPORTS) as Sport[]
  return (
    <>
      <Button outline onClick={start} data-edit-open="">
        <PencilSquareIcon />
        Edit
      </Button>
      <Dialog open={open} onClose={setOpen}>
        <form onSubmit={submit} noValidate data-form="workout-edit">
          <DialogTitle>Edit the workout</DialogTitle>
          <DialogDescription>
            Your own name for it, its sport, and how hard it felt. A new sport works its numbers out again.
          </DialogDescription>
          <DialogBody>
            <FieldGroup>
              <Field>
                <Label>Name</Label>
                <Input name="name" value={name} autoComplete="off" maxLength={NAME_MAX + 50}
                  invalid={errors.name !== undefined} onChange={(event) => setName(event.target.value)} />
                <Description>Empty: the sport&apos;s own name.</Description>
                {shown('name')}
              </Field>
              <Field>
                <Label>Sport</Label>
                <Select name="sport_override" value={sport} invalid={errors.sport_override !== undefined}
                  onChange={(event) => setSport(event.target.value)}>
                  <option value="">As the file says{fileSport ? ` (${fileSport})` : ''}</option>
                  {sports.map((key) => <option key={key} value={key}>{SPORTS[key].label}</option>)}
                </Select>
                {shown('sport_override')}
              </Field>
              <Field>
                <Label>How hard it felt (RPE, up to 10)</Label>
                <Input name="rpe" value={rpe} inputMode="decimal" autoComplete="off"
                  invalid={errors.rpe !== undefined} onChange={(event) => setRpe(event.target.value)} />
                <Description>Empty: no rating. A strength session&apos;s load comes from it.</Description>
                {shown('rpe')}
              </Field>
            </FieldGroup>
            {other && <div className="mt-6"><Problem error={save.error} /></div>}
          </DialogBody>
          <DialogActions>
            <Button plain onClick={() => setOpen(false)}>Cancel</Button>
            <Button type="submit" disabled={save.isPending} data-edit-save="">Save</Button>
          </DialogActions>
        </form>
      </Dialog>
    </>
  )
}
