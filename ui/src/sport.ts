// The one sport module (step 7a): how each of the engine's sport families is named, coloured and measured on
// the pages. Keyed by the API's `Sport` enum (web/openapi.json, the engine's families), so a family the module
// doesn't name is a type error here, and one it names that the API doesn't have is one too.
import type { ComponentProps } from 'react'
import type { components } from './api/openapi'
import type { Badge } from './catalyst/badge'
import { NONE, pace, speed, type PacePer } from './format/units'

export type Sport = components['schemas']['Sport']
type BadgeColor = NonNullable<ComponentProps<typeof Badge>['color']>

/** How a workout's pace or speed is shown: a pace per a distance, a speed, or neither (strength). */
export type Rate = { kind: 'pace'; per: PacePer } | { kind: 'speed' } | { kind: 'none' }

export type SportInfo = {
  label: string // the sport's name, on its badge
  name: string // a workout's default name, when the athlete gave it none
  indoorName: string // the same, indoors
  badge: BadgeColor // Catalyst's badge colour
  dot: string // the calendar's dot on a phone (a Tailwind class, written out so the build keeps it)
  ring: string // the same colour as a ring: the hollow dot of a workout entered by hand (written out too)
  rate: Rate
}

const PACE_KM: Rate = { kind: 'pace', per: 1000 }
const SPEED: Rate = { kind: 'speed' }

export const SPORTS: Record<Sport, SportInfo> = {
  ride: {
    label: 'Ride', name: 'Ride', indoorName: 'Indoor ride', badge: 'blue', dot: 'bg-blue-500', ring: 'ring-blue-500',
    rate: SPEED,
  },
  run: {
    label: 'Run', name: 'Run', indoorName: 'Treadmill run', badge: 'orange', dot: 'bg-orange-500',
    ring: 'ring-orange-500', rate: PACE_KM,
  },
  swim: {
    label: 'Swim', name: 'Swim', indoorName: 'Pool swim', badge: 'cyan', dot: 'bg-cyan-500', ring: 'ring-cyan-500',
    rate: { kind: 'pace', per: 100 },
  },
  walk_hike: {
    label: 'Walk or hike', name: 'Walk or hike', indoorName: 'Indoor walk', badge: 'green', dot: 'bg-green-600',
    ring: 'ring-green-600', rate: PACE_KM,
  },
  ski: {
    label: 'Ski', name: 'Ski', indoorName: 'Indoor ski', badge: 'sky', dot: 'bg-sky-400', ring: 'ring-sky-400',
    rate: SPEED,
  },
  row: {
    label: 'Row', name: 'Row', indoorName: 'Indoor row', badge: 'teal', dot: 'bg-teal-500', ring: 'ring-teal-500',
    rate: { kind: 'pace', per: 500 },
  },
  other: {
    label: 'Other', name: 'Workout', indoorName: 'Indoor workout', badge: 'zinc', dot: 'bg-zinc-400',
    ring: 'ring-zinc-400', rate: SPEED,
  },
  multisport: {
    label: 'Multisport', name: 'Multisport', indoorName: 'Indoor multisport', badge: 'fuchsia', dot: 'bg-fuchsia-500',
    ring: 'ring-fuchsia-500', rate: SPEED,
  },
  strength: {
    label: 'Strength', name: 'Strength', indoorName: 'Strength', badge: 'violet', dot: 'bg-violet-500',
    ring: 'ring-violet-500', rate: { kind: 'none' },
  },
}

/** The one short phrase that marks a workout without a file (`has_file` false: a row of Strava's list entered by
 * hand, importer part 2) on the list, the calendar and its page: it has no map, no charts and no records. */
export const ENTERED_BY_HAND = 'Entered by hand'

/** A workout's name: the athlete's own, else the sport's default (indoors or not). */
export function workoutName(workout: { name: string; sport: Sport; indoor: boolean }): string {
  if (workout.name.trim() !== '') return workout.name
  const info = SPORTS[workout.sport]
  return workout.indoor ? info.indoorName : info.name
}

// Over this, a cadence counts both feet already (the engine's number, `step_rate` in load/heart_rate.py: a leg
// doesn't make 125 strides a minute). A test holds the two equal.
export const CADENCE_PER_LEG_MAX = 125

/** How a workout's cadence is shown: the unit, and what a recorded value is multiplied by. */
export type Cadence = { unit: string; times: 1 | 2 }

/** The cadence of a workout: steps a minute for a run, a walk or a hike, as recorded for every other sport (a
 * ride's turns a minute). A watch records the strides of one leg, so the steps are twice that, unless the source
 * counts both feet already. **One decision for a whole workout**, from its average as recorded: its page and its
 * chart both ask here with the same average, so they always agree, whatever a slow stretch or a zoom shows. */
export function cadenceOf(sport: Sport, average: number | null): Cadence {
  if (sport !== 'run' && sport !== 'walk_hike') return { unit: '/min', times: 1 }
  return { unit: 'steps/min', times: average !== null && average > CADENCE_PER_LEG_MAX ? 1 : 2 }
}

/** A workout's average cadence for reading: "164 steps/min", "88 /min". */
export function cadenceText(sport: Sport, average: number): string {
  const { unit, times } = cadenceOf(sport, average)
  return `${Math.round(average * times)} ${unit}`
}

/** The label of a workout's pace or speed column for its sport. */
export function rateLabel(sport: Sport): string {
  const { rate } = SPORTS[sport]
  return rate.kind === 'pace' ? 'Pace' : rate.kind === 'speed' ? 'Speed' : ''
}

/** A workout's pace or speed, as its sport shows it, from the server's cleaned average speed. */
export function rateText(sport: Sport, avgSpeedMps: number | null | undefined): string {
  const { rate } = SPORTS[sport]
  if (rate.kind === 'pace') return pace(avgSpeedMps, rate.per)
  if (rate.kind === 'speed') return speed(avgSpeedMps)
  return NONE
}
