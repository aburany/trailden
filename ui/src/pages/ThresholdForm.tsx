// Typing in thresholds: a dialog for one card of the page (running, cycling...), whose values belong together. An
// empty field is a value that doesn't change. They count from a day (today, unless another is chosen) or for all
// the past workouts; while a value is typed the form says when it would give way to a later one. A pace is typed as
// "4:35". The server checks everything again; its refusal shows at the field it is about, and the threshold and max
// heart rates that don't go together are named with their day (`clashText`).
//
// While the dialog is open nothing reloads the page (`holdReloads`), and a save that doesn't get through keeps what is
// typed (`SaveProblem`).
import { useEffect, useState, type FormEvent } from 'react'
import { ApiError, holdReloads } from '../api/client'
import { useThresholdChange, type ThresholdKey, type Thresholds } from '../api/thresholds'
import { Button } from '../catalyst/button'
import { Dialog, DialogActions, DialogBody, DialogDescription, DialogTitle } from '../catalyst/dialog'
import { Description, ErrorMessage, Field, FieldGroup, Fieldset, Label, Legend } from '../catalyst/fieldset'
import { Input } from '../catalyst/input'
import { Radio, RadioField, RadioGroup } from '../catalyst/radio'
import type { Day } from '../format/units'
import { SaveProblem } from './Problem'
import {
  KEYS, changeProblemText, clashText, effectText, exampleText, isHeartRate, refusals, typedValue, unitText, valueText, type Group,
} from './thresholdText'

const NOT_A_PACE = 'Minutes and seconds, such as '
const NOT_A_NUMBER = 'A number, such as '
const NOT_BEATS = 'Whole beats, such as '

export function ThresholdForm({ group, page, firstWorkout, onClose, onSaved }: {
  group: Group; page: Thresholds; firstWorkout: Day | null; onClose: () => void; onSaved: () => void
}) {
  const save = useThresholdChange()
  const [texts, setTexts] = useState<Partial<Record<ThresholdKey, string>>>({})
  const [from, setFrom] = useState<'day' | 'all'>('day')
  const [day, setDay] = useState<Day>(page.today)
  const [checked, setChecked] = useState(false) // Save was pressed: now what is not a value is said
  const [sent, setSent] = useState<ThresholdKey[]>([])
  useEffect(() => holdReloads(), [])

  const since = from === 'all' ? null : day
  const values: Partial<Record<ThresholdKey, number>> = {}
  const wrong: ThresholdKey[] = []
  for (const key of group.keys) {
    const value = typedValue(key, texts[key] ?? '')
    if (value === undefined) wrong.push(key)
    else if (value !== null) values[key] = value
  }
  const typed = Object.keys(values) as ThresholdKey[]
  const clash = group.id === 'body' || day === '' ? null : clashText(page.keys, values, since, group.id, firstWorkout)
  const refused = refusals(save.error, sent, page.keys)
  const named = Object.keys(refused).length > 0

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (save.isPending) return
    setChecked(true)
    save.reset()
    if (wrong.length > 0 || typed.length === 0 || (from === 'day' && day === '')) return
    setSent(typed)
    save.mutate({ kind: 'set', sent: { since, values: typed.map((key) => ({ key, value: values[key] ?? 0 })) } },
      { onSuccess: onSaved })
  }
  const change = (key: ThresholdKey, text: string) => {
    setTexts((held) => ({ ...held, [key]: text }))
    if (save.isError) save.reset()
  }

  return (
    <Dialog open onClose={onClose}>
      <form onSubmit={submit} noValidate data-form="thresholds" data-group={group.id}>
        <DialogTitle>{group.id === 'body' ? 'Resting heart rate' : `Your thresholds, ${group.label.toLowerCase()}`}</DialogTitle>
        <DialogDescription>
          {group.keys.length > 1 ? 'Fill in what changes, and leave the rest empty. ' : ''}
          The load, fitness and form are then worked out again from that day on.
        </DialogDescription>
        <DialogBody>
          <FieldGroup>
            {group.keys.map((key) => {
              const found = page.keys.find((item) => item.key === key)
              const now = found?.in_force ?? null
              const pace = KEYS[key].unit.kind === 'pace'
              const value = values[key]
              const effect = value === undefined || found === undefined || day === '' ? null : effectText(key, found.entries, since, firstWorkout)
              const problem = checked && wrong.includes(key) ? `${pace ? NOT_A_PACE : isHeartRate(key) ? NOT_BEATS : NOT_A_NUMBER}${exampleText(key)}.` : refused[key]
              return (
                <Field key={key}>
                  <Label>{KEYS[key].label} ({unitText(key)})</Label>
                  <Input name={key} value={texts[key] ?? ''} autoComplete="off" inputMode={pace ? 'text' : isHeartRate(key) ? 'numeric' : 'decimal'} maxLength={12}
                    placeholder={now === null ? `such as ${exampleText(key)}` : `now ${valueText(key, now.value)}`}
                    invalid={problem !== undefined} onChange={(event) => change(key, event.target.value)} />
                  {effect !== null && <Description data-effect={key}>{effect}</Description>}
                  {problem !== undefined && <ErrorMessage data-refused={key}>{problem}</ErrorMessage>}
                </Field>
              )
            })}
            <Fieldset>
              <Legend>Counts from</Legend>
              <RadioGroup value={from} onChange={(value: string) => setFrom(value === 'all' ? 'all' : 'day')} name="from">
                <RadioField>
                  <Radio value="day" data-from="day" />
                  <Label>A day, and every workout after it</Label>
                </RadioField>
                <RadioField>
                  <Radio value="all" data-from="all" />
                  <Label>All my past workouts</Label>
                  <Description>As if it had always been this. It gives way to a later value, where one is set.</Description>
                </RadioField>
              </RadioGroup>
            </Fieldset>
            {from === 'day' && (
              <Field>
                <Label>Day</Label>
                <Description>From midnight at home, also for a workout on a trip.</Description>
                <Input type="date" name="since" value={day} max={page.today} invalid={refused.since !== undefined || (checked && day === '')}
                  onChange={(event) => { setDay(event.target.value); if (save.isError) save.reset() }} />
                {(refused.since !== undefined || (checked && day === '')) && (
                  <ErrorMessage data-refused="since">{refused.since ?? 'Choose a day.'}</ErrorMessage>
                )}
              </Field>
            )}
          </FieldGroup>
          {clash !== null && <p className="mt-6 text-base/6 text-amber-700 sm:text-sm/6 dark:text-amber-400" data-clash="">{clash}</p>}
          {checked && typed.length === 0 && wrong.length === 0 && (
            <p className="mt-6 text-base/6 text-red-700 sm:text-sm/6 dark:text-red-400" data-nothing-typed="">Nothing is filled in.</p>
          )}
          {save.isError && !(named && save.error instanceof ApiError) && (
            <div className="mt-6"><SaveProblem error={save.error} what={changeProblemText(save.error)} /></div>
          )}
        </DialogBody>
        <DialogActions>
          <Button plain onClick={onClose}>Cancel</Button>
          <Button type="submit" className="aria-disabled:opacity-50" aria-disabled={save.isPending} data-thresholds-save="">Save</Button>
        </DialogActions>
      </form>
    </Dialog>
  )
}
