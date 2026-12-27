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
  mark: string // the shape of its mark in the calendar, no two alike: never the colour alone (a path in a 10 by 10 box)
  colour: string // the mark's colour (a Tailwind class, written out so the build keeps it)
  rate: Rate
}

const PACE_KM: Rate = { kind: 'pace', per: 1000 }
const SPEED: Rate = { kind: 'speed' }

export const SPORTS: Record<Sport, SportInfo> = {
  ride: {
    label: 'Ride', name: 'Ride', indoorName: 'Indoor ride', badge: 'blue', mark: 'M1.5 1.5h7v7h-7z', colour: 'text-blue-500',
    rate: SPEED,
  },
  run: {
    label: 'Run', name: 'Run', indoorName: 'Treadmill run', badge: 'orange', mark: 'M5 1a4 4 0 1 0 0 8a4 4 0 1 0 0-8z', colour: 'text-orange-500',
    rate: PACE_KM,
  },
  swim: {
    label: 'Swim', name: 'Swim', indoorName: 'Pool swim', badge: 'cyan', mark: 'M.7 1.3h8.6L5 9z', colour: 'text-cyan-500',
    rate: { kind: 'pace', per: 100 },
  },
  walk_hike: {
    label: 'Walk or hike', name: 'Walk or hike', indoorName: 'Indoor walk', badge: 'green', mark: 'M5 .5L9.5 5L5 9.5L.5 5z', colour: 'text-green-600',
    rate: PACE_KM,
  },
  ski: {
    label: 'Ski', name: 'Ski', indoorName: 'Indoor ski', badge: 'sky', mark: 'M5 1l4.3 7.7H.7z', colour: 'text-sky-400',
    rate: SPEED,
  },
  row: {
    label: 'Row', name: 'Row', indoorName: 'Indoor row', badge: 'teal', mark: 'M.5 3h9v4h-9z', colour: 'text-teal-500',
    rate: { kind: 'pace', per: 500 },
  },
  other: {
    label: 'Other', name: 'Workout', indoorName: 'Indoor workout', badge: 'zinc', mark: 'M3.5 .7h3v2.8h2.8v3H6.5v2.8h-3V6.5H.7v-3h2.8z', colour: 'text-zinc-400',
    rate: SPEED,
  },
  multisport: {
    label: 'Multisport', name: 'Multisport', indoorName: 'Indoor multisport', badge: 'fuchsia', mark: 'M5 .5l1.4 3l3.2.4l-2.4 2.2l.7 3.3L5 7.8L2.1 9.4l.7-3.3L.4 3.9l3.2-.4z', colour: 'text-fuchsia-500',
    rate: SPEED,
  },
  strength: {
    label: 'Strength', name: 'Strength', indoorName: 'Strength', badge: 'violet', mark: 'M.7 1h2v3h4.6V1h2v8h-2V6H2.7v3h-2z', colour: 'text-violet-500',
    rate: { kind: 'none' },
  },
}

/** The one short phrase that marks a workout without a file (`has_file` false: a row of Strava's list entered by
 * hand, importer part 2) on the list, the calendar and its page: it has no map, no charts and no records. */
export const ENTERED_BY_HAND = 'Entered by hand'

/** The one phrase for a workout he marked so (`not_training`: a boat trip, a drive): the switch on its page and the
 * quiet badge on the list, the calendar and Home. It is in none of the numbers. */
export const NOT_TRAINING = 'Not training'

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
