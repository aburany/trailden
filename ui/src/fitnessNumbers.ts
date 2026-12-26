// The one place a day's fitness numbers get their names and their digits: the Fitness page's day panel and Home both
// ask here, so the same day can't read in two ways.
import type { Stat } from './blocks/stats'
import type { components } from './api/openapi'
import { percent, pointsOne } from './format/units'

export type FormUnit = components['schemas']['FormUnit']
type Value = number | null | undefined

/** A form in its unit: points for all sports together, a percentage for one sport. */
export function formText(unit: FormUnit, value: Value): string {
  return unit === 'percent' ? percent(value) : pointsOne(value)
}

/** Fitness, fatigue, form and the usual level of form. `usual`: a sport's own (null: none that day); left out for
 * all sports together, whose usual level is always 0. */
export function fitnessStats({ unit, fitness, fatigue, form, usual }: {
  unit: FormUnit; fitness: Value; fatigue: Value; form: Value; usual?: number | null
}): Stat[] {
  const stats: Stat[] = [
    { key: 'fitness', name: 'Fitness', value: pointsOne(fitness) },
    { key: 'fatigue', name: 'Fatigue', value: pointsOne(fatigue) },
    { key: 'form', name: 'Form', value: form == null ? 'none' : formText(unit, form) },
  ]
  if (usual !== undefined) {
    stats.push({ key: 'usual', name: 'Usual level of form', value: usual === null ? 'none' : percent(usual) })
  } else if (unit === 'points') {
    stats.push({ key: 'usual', name: 'Usual level of form', value: '0' })
  }
  return stats
}
