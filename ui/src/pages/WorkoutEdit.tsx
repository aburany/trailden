// The edit form of a workout (step 7b): its name, its sport, and the rating of the session (RPE, CR-10), saved
// with `PUT /api/v1/workouts/<id>/edit` (the CSRF token, by the fetch wrapper). The first text the athlete types
// that the app stores: shown as text everywhere (React never makes markup of it). The server checks every field
// (`noValidate`: the browser's own checks would hide the server's codes); a refusal shows under its field, and
// one that names no field (the athlete's lock busy, streams gone, a field the form doesn't have) above the
// buttons (editFields.ts). The dialog closes as soon as the save answers; the page shows the new numbers at
// once, and that the records and fitness are being worked out again (the freshness notice). The RPE takes a
// decimal comma ("7,5"). No delete button (design review, S12).
//
// Page fixes: an empty name or rating says what it gives (`nameHint`, `ratingHint`), and shows it in the empty
// field: the title the workout came with, the list's rating. While the form is open the page never reloads by
// itself (`holdReloads`), and a save that meets an unreachable server says that nothing was saved: what is typed
// stays, and Save can be pressed again (`SaveProblem`).
import { PencilSquareIcon } from '@heroicons/react/16/solid'
import { useEffect, useState, type FormEvent } from 'react'
import { holdReloads } from '../api/client'
import { useSaveWorkoutEdit, type WorkoutDetail, type WorkoutEditIn } from '../api/workout'
import { Button } from '../catalyst/button'
import { Dialog, DialogActions, DialogBody, DialogDescription, DialogTitle } from '../catalyst/dialog'
import { Description, ErrorMessage, Field, FieldGroup, Label } from '../catalyst/fieldset'
import { Input } from '../catalyst/input'
import { Select } from '../catalyst/select'
import { SPORTS, type Sport } from '../sport'
import { MESSAGES, NAME_MAX, fieldErrors, isFormProblem, nameHint, ratingHint, rpeOf, rpeText, saveProblemText, type FieldName } from './editFields'
import { SaveProblem } from './Problem'

export function WorkoutEdit({ found }: { found: WorkoutDetail }) {
  const id = found.workout.id
  const save = useSaveWorkoutEdit(id)
  const [open, setOpen] = useState(false)
  const [name, setName] = useState('')
  const [sport, setSport] = useState('')
  const [rpe, setRpe] = useState('')
  const fileSport = found.as_recorded.sport
  // A workout entered by hand has no file: its own sport is the list's.
  const ownSport = found.workout.has_file ? 'As the file says' : 'As entered'

  const nameEmpty = nameHint(found)
  const ratingEmpty = ratingHint(found)
  // While the form is open, nothing the page asks by itself may reload the tab: what is typed would be gone.
  useEffect(() => (open ? holdReloads() : undefined), [open])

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
  const other = save.isError && isFormProblem(save.error)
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
                <Input name="name" value={name} autoComplete="off" maxLength={NAME_MAX + 50} placeholder={nameEmpty.placeholder}
                  invalid={errors.name !== undefined} onChange={(event) => setName(event.target.value)} />
                <Description data-hint="name">{nameEmpty.text}</Description>
                {shown('name')}
              </Field>
              <Field>
                <Label>Sport</Label>
                <Select name="sport_override" value={sport} invalid={errors.sport_override !== undefined}
                  onChange={(event) => setSport(event.target.value)}>
                  <option value="">{ownSport}{fileSport ? ` (${fileSport})` : ''}</option>
                  {sports.map((key) => <option key={key} value={key}>{SPORTS[key].label}</option>)}
                </Select>
                {shown('sport_override')}
              </Field>
              <Field>
                <Label>How hard it felt (RPE, up to 10)</Label>
                <Input name="rpe" value={rpe} inputMode="decimal" autoComplete="off" placeholder={ratingEmpty.placeholder}
                  invalid={errors.rpe !== undefined} onChange={(event) => setRpe(event.target.value)} />
                <Description data-hint="rpe">{ratingEmpty.text}</Description>
                {shown('rpe')}
              </Field>
            </FieldGroup>
            {other && <div className="mt-6"><SaveProblem error={save.error} what={saveProblemText(save.error)} /></div>}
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
