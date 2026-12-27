// The one place a day's fitness numbers get their names and their digits: the Fitness page's day panel and Home both
// ask here, so the same day can't read in two ways.
import type { Stat } from './blocks/stats'
import type { components } from './api/openapi'
import { percent, pointsOne } from './format/units'

export type FormUnit = components['schemas']['FormUnit']
type Value = number | null | undefined

/** A form in its unit: points for all sports together, a percentage for one sport. Always with its sign ("+10.3"): a
 * form is a difference, and its sign is what it says. */
export function formText(unit: FormUnit, value: Value): string {
  const text = unit === 'percent' ? percent(value) : pointsOne(value)
  return /^[1-9]|^0\.[1-9]/.test(text) ? `+${text}` : text
}

/** Fitness, fatigue, form and a sport's usual level of form. The form is made from the numbers of the day before, not
 * from the two next to it, and says so (`formFrom`; report B, B4: 75.6 and 80.4 stood next to a form of 10.3). `usual`:
 * a sport's own (null: none that day); left out for all sports together, whose usual level is always 0: no number. */
export function fitnessStats({ unit, fitness, fatigue, form, usual, formFrom }: {
  unit: FormUnit; fitness: Value; fatigue: Value; form: Value; usual?: number | null; formFrom: 'yesterday' | 'the day before'
}): Stat[] {
  const stats: Stat[] = [
    { key: 'fitness', name: 'Fitness', value: pointsOne(fitness) },
    { key: 'fatigue', name: 'Fatigue', value: pointsOne(fatigue) },
    { key: 'form', name: 'Form', value: form == null ? 'none' : formText(unit, form),
      ...(form == null ? {} : { note: `from ${formFrom}’s numbers` }) },
  ]
  if (usual !== undefined) {
    stats.push({ key: 'usual', name: 'Usual level of form', value: usual === null ? 'none' : percent(usual) })
  }
  return stats
}
