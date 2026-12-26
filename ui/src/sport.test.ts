// The sport module names every family of the API's `Sport` enum (web/openapi.json, the engine's families).
// The type `Record<Sport, SportInfo>` already makes a missing or an extra family a compile error; this checks
// the same at run time against the contract file itself, and how each sport shows its pace or speed.
import { readFile } from 'node:fs/promises'
import { describe, expect, it } from 'vitest'
import { NONE } from './format/units'
import { CADENCE_PER_LEG_MAX, SPORTS, cadenceOf, rateLabel, rateText, workoutName } from './sport'

describe('the sport module', () => {
  it('names exactly the families of the contract, in its order', async () => {
    const contract = JSON.parse(await readFile(new URL('../../web/openapi.json', import.meta.url), 'utf8'))
    expect(Object.keys(SPORTS)).toEqual(contract.components.schemas.Sport.enum)
  })
  it('shows pace for running, walking, swimming and rowing, speed for riding, and neither for strength', () => {
    expect(rateText('run', 1000 / 300)).toBe('5:00 /km')
    expect(rateText('walk_hike', 1000 / 720)).toBe('12:00 /km')
    expect(rateText('swim', 100 / 110)).toBe('1:50 /100 m')
    expect(rateText('row', 500 / 125)).toBe('2:05 /500 m')
    expect(rateText('ride', 8)).toBe('28.8 km/h')
    expect(rateText('strength', 3)).toBe(NONE)
    expect(rateText('run', null)).toBe(NONE)
    expect([rateLabel('run'), rateLabel('ride'), rateLabel('strength')]).toEqual(['Pace', 'Speed', ''])
  })
  it('gives a workout without a name its sport\'s default, and keeps a name as typed', () => {
    expect(workoutName({ name: '', sport: 'ride', indoor: true })).toBe('Indoor ride')
    expect(workoutName({ name: '  ', sport: 'run', indoor: false })).toBe('Run')
    expect(workoutName({ name: '<b>Hill</b> repeats', sport: 'run', indoor: false })).toBe('<b>Hill</b> repeats')
  })
  it('doubles a cadence on foot by the engine\'s own rule (page fixes, S4)', async () => {
    // The engine's number (load/heart_rate.py, `step_rate`): over it the source counts both feet already.
    const engine = await readFile(new URL('../../engine/src/trailden_engine/load/heart_rate.py', import.meta.url), 'utf8')
    expect(Number(/^CADENCE_PER_LEG_MAX = ([0-9.]+)$/m.exec(engine)?.[1])).toBe(CADENCE_PER_LEG_MAX)
    expect([82, 125, 125.1, 168, null].map((average) => cadenceOf('run', average).times)).toEqual([2, 2, 1, 1, 2])
    expect(cadenceOf('ride', 82)).toEqual({ unit: '/min', times: 1 })
  })
  it('has a badge colour and a dot for every sport, all different', () => {
    const infos = Object.values(SPORTS)
    expect(new Set(infos.map((info) => info.badge)).size).toBe(infos.length)
    expect(new Set(infos.map((info) => info.dot)).size).toBe(infos.length)
    expect(infos.every((info) => /^bg-[a-z]+-\d{3}$/.test(info.dot))).toBe(true)
    // The hollow dot of a workout entered by hand: the same colour as a ring.
    expect(infos.every((info) => info.ring === info.dot.replace(/^bg-/, 'ring-'))).toBe(true)
  })
})
