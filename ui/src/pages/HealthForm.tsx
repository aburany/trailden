// Typing in one value for the page "Health": a dialog for each kind. A measured number is never filled in from the last
// one (that is a new measurement); what stays the same is: the height, the unit, the ticks, the answers. The server checks
// everything again, and its refusal shows at the field it is about.
//
// While the dialog is open nothing reloads the page (`holdReloads`), and a save that doesn't get through keeps what is
// typed (`SaveProblem`): the server stores the same value of the same day once.
import { useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { ApiError, holdReloads } from '../api/client'
import { useHealthChange, type Health, type HealthEntry, type HealthEntryIn, type HealthKind } from '../api/health'
import { Button } from '../catalyst/button'
import { Checkbox, CheckboxField } from '../catalyst/checkbox'
import { Dialog, DialogActions, DialogBody, DialogDescription, DialogTitle } from '../catalyst/dialog'
import { Description, ErrorMessage, Field, FieldGroup, Fieldset, Label, Legend } from '../catalyst/fieldset'
import { Input } from '../catalyst/input'
import { Radio, RadioField, RadioGroup } from '../catalyst/radio'
import { Select } from '../catalyst/select'
import { MONTHS, type Day } from '../format/units'
import {
  ALCOHOL, ALCOHOL_NOTE, PROBLEMS, QUESTIONS, refusedText, typedNumber, typedWhole, unansweredText, unitOfCholesterol, unitOfSugar, unsaidText,
} from './healthText'
import { SaveProblem } from './Problem'

type Given = Omit<HealthEntryIn, 'day'>
type FormProps = { page: Health; last: HealthEntry | undefined; onClose: () => void }

/** One form's day, its Save and the server's refusals. `built`: what would be sent; null: something is missing. */
function useEntry({ page, onClose }: FormProps, unit: string | null = null) {
  const save = useHealthChange()
  const [day, setDay] = useState<Day>(page.today)
  const [checked, setChecked] = useState(false) // Save was pressed: now what is missing is said
  useEffect(() => holdReloads(), [])
  const detail = save.error instanceof ApiError && save.error.status === 422 ? save.error.detail?.[0] : undefined
  const field = detail === undefined ? null : String(detail.loc.at(-1))
  return {
    save, day, setDay, checked,
    /** The words under a field: the server's refusal, or (once Save was pressed) what is wrong with what is typed. */
    problem: (name: string, wrong: string | null): string | null => (
      detail !== undefined && field === name ? refusedText(detail.type, name, unit) : checked ? wrong : null),
    changed: () => { if (save.isError) save.reset() },
    submit: (event: FormEvent, built: Given | null) => {
      event.preventDefault()
      if (save.isPending) return
      setChecked(true)
      save.reset()
      if (built === null || day === '') return
      save.mutate({ kind: 'type', sent: { day, ...built } }, { onSuccess: onClose })
    },
    /** What the server refused that is none of the fields on the form; null: nothing, or it is said at its field. */
    unsaid: (shown: readonly string[]) => (detail === undefined ? null : unsaidText([detail], shown, unit)),
    named: field !== null,
  }
}
type Entry = ReturnType<typeof useEntry>

/** `shown`: the fields of the server's refusals that say so themselves. Anything else is said above Save. */
function Shell({ entry, kind, title, about, dayLabel, shown = [], built, wide = false, onClose, children }: {
  entry: Entry; kind: HealthKind; title: string; about?: string; dayLabel: string; shown?: readonly string[]; built: Given | null; wide?: boolean
  onClose: () => void; children: ReactNode
}) {
  const { save } = entry
  const unsaid = entry.unsaid(shown)
  const wrongDay = entry.problem('day', entry.day === '' ? 'Choose a day.' : null)
  return (
    <Dialog open onClose={onClose} size={wide ? '2xl' : 'lg'}>
      <form onSubmit={(event) => entry.submit(event, built)} noValidate data-form={`health-${kind}`}>
        <DialogTitle>{title}</DialogTitle>
        {about !== undefined && <DialogDescription>{about}</DialogDescription>}
        <DialogBody>
          <FieldGroup>
            {children}
            <Field>
              <Label>{dayLabel}</Label>
              <DayInput entry={entry} invalid={wrongDay !== null} />
              {wrongDay !== null && <ErrorMessage data-refused="day">{wrongDay}</ErrorMessage>}
            </Field>
          </FieldGroup>
          {save.isError && (!entry.named || unsaid !== null) && (
            <div className="mt-6"><SaveProblem error={save.error} what={unsaid ?? (save.error instanceof ApiError ? PROBLEMS[save.error.code] ?? null : null)} /></div>
          )}
        </DialogBody>
        <DialogActions>
          <Button plain onClick={onClose}>Cancel</Button>
          <Button type="submit" disabled={save.isPending} data-health-save="">Save</Button>
        </DialogActions>
      </form>
    </Dialog>
  )
}

function DayInput({ entry, invalid }: { entry: Entry; invalid: boolean }) {
  return (
    <Input type="date" name="day" value={entry.day} invalid={invalid}
      onChange={(event) => { entry.setDay(event.target.value); entry.changed() }} />
  )
}

function NumberField({ entry, name, label, about, text, onText, wrong, example, whole = false, focus = false }: {
  entry: Entry; name: string; label: string; about?: string; text: string; onText: (text: string) => void; wrong: string | null; example: string
  whole?: boolean; focus?: boolean
}) {
  const problem = entry.problem(name, wrong)
  return (
    <Field>
      <Label>{label}</Label>
      {about !== undefined && <Description>{about}</Description>}
      <Input name={name} value={text} autoComplete="off" inputMode={whole ? 'numeric' : 'decimal'} maxLength={8} autoFocus={focus}
        placeholder={`such as ${example}`} invalid={problem !== null} onChange={(event) => { onText(event.target.value); entry.changed() }} />
      {problem !== null && <ErrorMessage data-refused={name}>{problem}</ErrorMessage>}
    </Field>
  )
}

function Tick({ name, label, checked, onChange }: { name: string; label: string; checked: boolean; onChange: (yes: boolean) => void }) {
  return (
    <CheckboxField>
      <Checkbox name={name} checked={checked} onChange={onChange} />
      <Label>{label}</Label>
    </CheckboxField>
  )
}

function Choice<Key extends string>({ name, legend, value, choices, onChange }: {
  name: string; legend: string; value: Key | null; choices: readonly (readonly [Key, string])[]; onChange: (key: Key) => void
}) {
  return (
    <Fieldset>
      <Legend>{legend}</Legend>
      <RadioGroup name={name} value={value ?? ''} onChange={(key: string) => onChange(key as Key)}>
        {choices.map(([key, label]) => (
          <RadioField key={key}>
            <Radio value={key} data-choice={`${name}-${key}`} />
            <Label>{label}</Label>
          </RadioField>
        ))}
      </RadioGroup>
    </Fieldset>
  )
}

const WHOLE = 'A whole number.'
const DECIMAL = 'A number, with up to two decimals.'

function HeightForm(props: FormProps) {
  const entry = useEntry(props)
  const [text, setText] = useState(props.last?.height ? String(props.last.height.centimetres) : '')
  const value = typedNumber(text)
  return (
    <Shell entry={entry} kind="height" title="Your height" about="The newest one counts for every day, also for a year ago."
      dayLabel="Measured on" shown={['centimetres']} built={typeof value === 'number' ? { height: { centimetres: value } } : null} onClose={props.onClose}>
      <NumberField entry={entry} name="centimetres" label="Height (cm)" text={text} onText={setText} example="172.5" focus
        wrong={typeof value === 'number' ? null : 'A number, such as 172.5.'} />
    </Shell>
  )
}

function PressureForm(props: FormProps) {
  const entry = useEntry(props)
  const [upper, setUpper] = useState('')
  const [lower, setLower] = useState('')
  const [treated, setTreated] = useState(props.last?.blood_pressure?.treated ?? false)
  const [high, low] = [typedWhole(upper), typedWhole(lower)]
  return (
    <Shell entry={entry} kind="blood_pressure" title="Your blood pressure" about="Both numbers of one reading, in mmHg."
      dayLabel="Measured on" shown={['upper', 'lower']} onClose={props.onClose}
      built={typeof high === 'number' && typeof low === 'number' ? { blood_pressure: { upper: high, lower: low, treated } } : null}>
      <NumberField entry={entry} name="upper" label="Upper number" text={upper} onText={setUpper} example="125" whole focus
        wrong={typeof high === 'number' ? null : WHOLE} />
      <NumberField entry={entry} name="lower" label="Lower number" text={lower} onText={setLower} example="82" whole
        wrong={typeof low === 'number' ? null : WHOLE} />
      <Tick name="treated" label="I take medicine for my blood pressure" checked={treated} onChange={setTreated} />
    </Shell>
  )
}

function CholesterolForm(props: FormProps) {
  const last = props.last?.cholesterol
  const [unit, setUnit] = useState(last?.unit ?? 'mmol_l')
  const entry = useEntry(props, unit)
  const [both, setBoth] = useState(last == null || last.total !== null)
  const [total, setTotal] = useState('')
  const [hdl, setHdl] = useState('')
  const [nonHdl, setNonHdl] = useState('')
  const [treated, setTreated] = useState(last?.treated ?? false)
  const [a, b, c] = [typedNumber(total), typedNumber(hdl), typedNumber(nonHdl)]
  const name = unitOfCholesterol(unit)
  const mmol = unit === 'mmol_l'
  const built = both
    ? (typeof a === 'number' && typeof b === 'number' ? { cholesterol: { unit, total: a, hdl: b, treated } } : null)
    : (typeof c === 'number' ? { cholesterol: { unit, non_hdl: c, treated } } : null)
  return (
    <Shell entry={entry} kind="cholesterol" title="Your cholesterol" about="From your lab report. The points come from the non-HDL: the total less the HDL."
      dayLabel="Blood taken on" shown={both ? ['total', 'hdl'] : ['non_hdl']} built={built} onClose={props.onClose}>
      <Choice name="unit" legend="Unit on the report" value={unit} onChange={(key) => { setUnit(key); entry.changed() }}
        choices={[['mmol_l', 'mmol/l'], ['mg_dl', 'mg/dl']]} />
      <Choice name="given" legend="What the report has" value={both ? 'both' : 'non_hdl'} onChange={(key) => { setBoth(key === 'both'); entry.changed() }}
        choices={[['both', 'Total and HDL'], ['non_hdl', 'Non-HDL']]} />
      {both ? (
        <>
          <NumberField entry={entry} name="total" label={`Total (${name})`} text={total} onText={setTotal} example={mmol ? '5.2' : '200'}
            wrong={typeof a === 'number' ? null : DECIMAL} />
          <NumberField entry={entry} name="hdl" label={`HDL (${name})`} text={hdl} onText={setHdl} example={mmol ? '1.4' : '55'}
            wrong={typeof b === 'number' ? null : DECIMAL} />
        </>
      ) : (
        <NumberField entry={entry} name="non_hdl" label={`Non-HDL (${name})`} text={nonHdl} onText={setNonHdl} example={mmol ? '3.8' : '145'}
          wrong={typeof c === 'number' ? null : DECIMAL} />
      )}
      <Tick name="treated" label="I take medicine for my cholesterol" checked={treated} onChange={setTreated} />
    </Shell>
  )
}

function SugarForm(props: FormProps) {
  const last = props.last?.blood_sugar
  const [unit, setUnit] = useState(last?.unit ?? 'percent')
  const entry = useEntry(props, unit)
  const [text, setText] = useState('')
  const [diabetes, setDiabetes] = useState(last?.diabetes ?? false)
  const percent = unit === 'percent'
  const value = percent ? typedNumber(text) : typedWhole(text)
  return (
    <Shell entry={entry} kind="blood_sugar" title="Your blood sugar" about="The long-term value, HbA1c, from your lab report."
      dayLabel="Blood taken on" shown={['value']} onClose={props.onClose}
      built={typeof value === 'number' ? { blood_sugar: { unit, value, diabetes } } : null}>
      <Choice name="unit" legend="Unit on the report" value={unit} onChange={(key) => { setUnit(key); entry.changed() }}
        choices={[['percent', '%'], ['mmol_mol', 'mmol/mol']]} />
      <NumberField entry={entry} name="value" label={`HbA1c (${unitOfSugar(unit)})`} text={text} onText={setText} example={percent ? '5.4' : '36'}
        whole={!percent} wrong={typeof value === 'number' ? null : percent ? DECIMAL : WHOLE} />
      <Tick name="diabetes" label="I have diabetes" checked={diabetes} onChange={setDiabetes} />
    </Shell>
  )
}

function SmokingForm(props: FormProps) {
  const last = props.last?.smoking
  const entry = useEntry(props)
  const [smoking, setSmoking] = useState(last?.smoking ?? null)
  const [month, setMonth] = useState(last?.stopped_month == null ? '' : String(last.stopped_month))
  const [year, setYear] = useState(last?.stopped_year == null ? '' : String(last.stopped_year))
  const [atHome, setAtHome] = useState(last?.smoke_at_home ?? false)
  const stopped = smoking === 'stopped'
  const yearNumber = typedWhole(year)
  const when = stopped && month !== '' && typeof yearNumber === 'number' ? { stopped_month: Number(month), stopped_year: yearNumber } : {}
  const built = smoking === null || (stopped && !('stopped_year' in when)) ? null
    : { smoking: { smoking, smoke_at_home: atHome, ...when } }
  const wrongMonth = entry.problem('stopped_month', stopped && month === '' ? 'Choose a month.' : null)
  return (
    <Shell entry={entry} kind="smoking" title="Smoking" dayLabel="Day of this answer" shown={stopped ? ['stopped_month', 'stopped_year'] : []} built={built} onClose={props.onClose}>
      <div>
        <Choice name="smoking" legend="Do you smoke?" value={smoking} onChange={(key) => { setSmoking(key); entry.changed() }}
          choices={[['never', 'I never smoked'], ['stopped', 'I stopped'], ['vapes', 'No cigarettes, but I vape or use another nicotine product'], ['smokes', 'I smoke']]} />
        {entry.checked && smoking === null && <p className="mt-3 text-base/6 text-red-600 sm:text-sm/6 dark:text-red-500" data-refused="smoking">Choose one.</p>}
      </div>
      {stopped && (
        <div className="grid grid-cols-2 gap-4">
          <Field>
            <Label>Month you stopped</Label>
            <Select name="stopped_month" value={month} invalid={wrongMonth !== null} onChange={(event) => { setMonth(event.target.value); entry.changed() }}>
              <option value="" disabled>Month</option>
              {MONTHS.map((text, n) => <option key={text} value={String(n + 1)}>{text}</option>)}
            </Select>
            {wrongMonth !== null && <ErrorMessage data-refused="stopped_month">{wrongMonth}</ErrorMessage>}
          </Field>
          <NumberField entry={entry} name="stopped_year" label="Year" text={year} onText={setYear} example="2015" whole
            wrong={typeof yearNumber === 'number' ? null : 'A year, such as 2015.'} />
        </div>
      )}
      <Tick name="smoke_at_home" label="Somebody smokes indoors at home" checked={atHome} onChange={setAtHome} />
    </Shell>
  )
}

function FoodForm(props: FormProps) {
  const entry = useEntry(props)
  const [answers, setAnswers] = useState<(boolean | null)[]>(props.last?.food?.answers ?? QUESTIONS.map(() => null))
  const open = unansweredText(answers)
  const answer = (at: number, yes: boolean) => {
    setAnswers((held) => held.map((one, n) => (n === at ? yes : one)))
    entry.changed()
  }
  return (
    <Shell entry={entry} kind="food" title="What you eat" about="16 questions about a usual week. It is stored once all of them have a yes or a no."
      dayLabel="Day of these answers" built={open === null ? { food: { answers: answers.map((one) => one === true) } } : null} wide onClose={props.onClose}>
      <ol className="divide-y divide-zinc-950/5 dark:divide-white/5">
        {QUESTIONS.map((question, n) => (
          <li key={question} className="py-4 first:pt-0" data-question={n + 1}>
            <Fieldset className="sm:flex sm:items-start sm:justify-between sm:gap-x-8">
              <Legend className="flex gap-x-2 font-normal!">
                <span className="w-6 flex-none text-zinc-500 tabular-nums dark:text-zinc-400">{n + 1}</span>
                <span>{question}</span>
              </Legend>
              <RadioGroup className="mt-3 ml-8 flex flex-none gap-x-8 space-y-0! sm:mt-0! sm:ml-0" name={`question-${n + 1}`}
                value={answers[n] === null ? '' : answers[n] ? 'yes' : 'no'} onChange={(key: string) => answer(n, key === 'yes')}>
                <RadioField className="gap-x-2!"><Radio value="yes" data-answer={`${n + 1}-yes`} /><Label>Yes</Label></RadioField>
                <RadioField className="gap-x-2!"><Radio value="no" data-answer={`${n + 1}-no`} /><Label>No</Label></RadioField>
              </RadioGroup>
            </Fieldset>
            {n === ALCOHOL && <p className="mt-2 ml-8 text-sm/6 text-zinc-500 dark:text-zinc-400" data-alcohol-note="">{ALCOHOL_NOTE}</p>}
          </li>
        ))}
      </ol>
      {entry.checked && open !== null && <p className="text-base/6 text-red-600 sm:text-sm/6 dark:text-red-500" data-refused="answers">{open}</p>}
    </Shell>
  )
}

const FORMS: Record<HealthKind, (props: FormProps) => ReactNode> = {
  height: HeightForm, blood_pressure: PressureForm, cholesterol: CholesterolForm, blood_sugar: SugarForm, smoking: SmokingForm, food: FoodForm,
}

export function HealthForm({ kind, page, onClose }: { kind: HealthKind; page: Health; onClose: () => void }) {
  const Form = FORMS[kind]
  return <Form page={page} last={page.entries.filter((entry) => entry.kind === kind && entry.readable).at(-1)} onClose={onClose} />
}
