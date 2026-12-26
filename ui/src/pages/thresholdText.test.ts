// The thresholds page's rules: values in people's units both ways, what a new value will count for, and the day on
// which a threshold heart rate would not be under its max.
import { describe, expect, it } from 'vitest'
import { ApiError } from '../api/client'
import type { ThresholdKey, ThresholdStored, ThresholdValues } from '../api/thresholds'
import {
  CHANGE_PROBLEMS, GROUPS, KEYS, changeProblemText, clashText, daysText, effectText, evidenceText, exampleText, filesText, hidesText, insteadText,
  limitsText, nextAfter, nothingText, refusals, replacedBy, reworksText, sinceText, sourceText, typedValue, valueText,
} from './thresholdText'

function stored(value: number, since: string | null, id = 1): ThresholdStored {
  return { id, value, since, accepted: false, confidence: 'high', back_dated: false, made_on: null }
}

function values(key: ThresholdKey, ...entries: ThresholdStored[]): ThresholdValues {
  return { key, low: 60, high: 230, in_force: null, entries }
}

describe('a value in people\'s units', () => {
  it('is a pace for running and swimming, never metres per second', () => {
    expect(valueText('run.critical_speed', 1000 / 275)).toBe('4:35 /km')
    expect(valueText('swim.css', 100 / 112)).toBe('1:52 /100 m')
    expect(valueText('ride.ftp', 284.6)).toBe('285 W')
    expect(valueText('athlete.resting_hr', 60)).toBe('60 bpm')
  })

  it('is read as typed: a pace as minutes and seconds, a decimal comma too', () => {
    expect(typedValue('run.critical_speed', ' 4:35 ')).toBeCloseTo(1000 / 275, 12)
    expect(typedValue('swim.css', '1:52')).toBeCloseTo(100 / 112, 12)
    expect(typedValue('ride.ftp', '250')).toBe(250)
    expect(typedValue('ride.ftp', '250,5')).toBe(250.5)
    expect(typedValue('run.max_hr', '191')).toBe(191)
    expect(typedValue('ride.ftp', ' ')).toBeNull()
  })

  it.each<[ThresholdKey, string]>([
    ['run.critical_speed', '4.35'], ['run.critical_speed', '4:75'], ['run.critical_speed', '275'], ['run.critical_speed', '0:00'],
    ['run.critical_speed', '4:35 /km'], ['ride.ftp', '4:35'], ['ride.ftp', '250 W'], ['ride.ftp', '0'], ['ride.ftp', '-250'],
    ['ride.ftp', '1e3'], ['run.max_hr', 'high'], ['run.max_hr', '191,5'], ['run.threshold_hr', '171.5'],
  ])('refuses what is not one: %s "%s"', (key, text) => {
    expect(typedValue(key, text)).toBeUndefined()
  })

  it('goes out and comes back as the same pace for every second', () => {
    for (let seconds = 120; seconds <= 900; seconds += 1) {
      const text = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
      expect(valueText('run.critical_speed', typedValue('run.critical_speed', text) as number)).toBe(`${text} /km`)
    }
  })

  it('names its limits the way they are typed', () => {
    expect(limitsText({ key: 'run.critical_speed', low: 1000 / 900, high: 1000 / 120 })).toBe('Between 2:00 and 15:00 min per km.')
    expect(limitsText({ key: 'ride.ftp', low: 20, high: 700 })).toBe('Between 20 and 700 W.')
  })
})

describe('the cards', () => {
  it('hold every value once', () => {
    expect(GROUPS.flatMap((group) => group.keys).sort()).toEqual(Object.keys(KEYS).sort())
  })
})

describe('where a value came from', () => {
  const now = { value: 190, confidence: 'high', since: '2026-03-10', back_dated: false } as const
  it('says it in words', () => {
    expect(sourceText({ ...now, source: 'typed' })).toBe('Typed in, from Tue 10 Mar 2026')
    expect(sourceText({ ...now, source: 'typed', since: null })).toBe('Typed in, for all your past workouts')
    expect(sourceText({ ...now, source: 'accepted', back_dated: true })).toBe('A suggestion you accepted, from your first workout, Tue 10 Mar 2026')
    expect(sourceText({ ...now, source: 'copied_from_run' })).toBe('The same as for running, from Tue 10 Mar 2026')
    expect(sourceText({ ...now, source: 'assumed', since: null })).toBe('A guess, until you type in yours or accept a suggestion')
    expect(sinceText(null)).toBe('for all your past workouts')
  })
})

describe('what a new value will count for', () => {
  const entries = [stored(230, '2024-01-10'), stored(250, '2025-06-02')]
  it('is until the next later one, which the form says', () => {
    expect(nextAfter(entries, '2024-05-01', '2024-01-10')?.value).toBe(250)
    expect(effectText('ride.ftp', entries, '2024-05-01', '2024-01-10')).toBe('This one counts until Mon 2 Jun 2025, where your 250 W starts.')
    expect(effectText('ride.ftp', entries, '2025-06-02', '2024-01-10')).toBeNull() // the same day: it takes its place
    expect(effectText('ride.ftp', entries, '2026-01-01', '2024-01-10')).toBeNull()
  })

  it('for all past workouts takes the place of one that counts from the first workout', () => {
    expect(nextAfter(entries, null, '2024-01-10')?.value).toBe(250)
    expect(nextAfter(entries, null, '2024-01-09')?.value).toBe(230)
    expect(nextAfter([stored(230, null)], null, '2024-01-09')).toBeNull()
    // An accepted first value counts from the first workout with a file: it gives way too, a typed one of that day not.
    expect(nextAfter([{ ...stored(238, '2026-03-02'), accepted: true, back_dated: true }], null, '2025-05-06')).toBeNull()
    expect(nextAfter([stored(238, '2026-03-02')], null, '2025-05-06')?.value).toBe(238)
  })
})

describe('a threshold heart rate that would not be under its max', () => {
  const keys = [values('run.threshold_hr', stored(170, '2025-01-01')), values('run.max_hr', stored(185, '2025-01-01'), stored(195, '2026-01-01'))]
  it('is said with its day', () => {
    expect(clashText(keys, { 'run.threshold_hr': 188 }, '2025-06-01', 'run', null))
      .toBe('From Sun 1 Jun 2025 the threshold would be 188 bpm and the max 185 bpm: a threshold must be under the max.')
    expect(clashText(keys, { 'run.max_hr': 165 }, '2024-06-01', 'run', null)).toBeNull() // before the threshold, and 185 follows
    expect(clashText(keys, { 'run.max_hr': 165 }, '2026-02-01', 'run', null)).toContain('From Sun 1 Feb 2026')
    expect(clashText(keys, { 'run.max_hr': 180, 'run.threshold_hr': 180 }, null, 'run', '2025-01-01')).toContain('For your past workouts')
  })

  it('is none when they fit, or when the other one is not set', () => {
    expect(clashText(keys, { 'run.threshold_hr': 188 }, '2026-01-01', 'run', null)).toBeNull()
    expect(clashText(keys, { 'run.threshold_hr': 200, 'run.max_hr': 210 }, '2026-02-01', 'run', null)).toBeNull()
    expect(clashText([], { 'ride.threshold_hr': 170 }, null, 'ride', null)).toBeNull()
    expect(clashText(keys, { 'run.critical_speed': 3.5 }, '2026-02-01', 'run', null)).toBeNull()
  })
})

describe('a refusal', () => {
  it('shows at the field it is about', () => {
    const keys = [values('ride.ftp'), values('run.max_hr')]
    const error = new ApiError(422, 'value_out_of_range', [{ loc: ['body', 'values', 1, 'value'], type: 'value_out_of_range' }])
    expect(refusals(error, ['ride.ftp', 'run.max_hr'], keys)).toEqual({ 'run.max_hr': 'Between 60 and 230 bpm.' })
    expect(refusals(new ApiError(422, 'day_refused', [{ loc: ['body', 'since'], type: 'day_refused' }]), ['ride.ftp'], keys))
      .toEqual({ since: 'A day up to today.' })
    expect(refusals(new ApiError(409, 'busy'), ['ride.ftp'], keys)).toEqual({})
  })

  it('of the whole change has its words', () => {
    for (const code of Object.keys(CHANGE_PROBLEMS)) expect(changeProblemText(new ApiError(409, code))).toBe(CHANGE_PROBLEMS[code])
    expect(changeProblemText(new Error('x'))).toBeNull()
  })
})

describe('the workouts a suggestion rests on', () => {
  const none = { workout_id: 7, day: '2026-03-02', sport: 'ride', hard: true, best_20min_power_w: null, best_20min_hr_bpm: null,
    best_hr_bpm: null, best_hr_window_s: null, peak_5s_hr_bpm: null, best_3min_speed_mps: null, best_5min_speed_mps: null,
    best_10min_speed_mps: null, best_20min_speed_mps: null } as const
  it('show the number that counts for this value', () => {
    const ride = { ...none, best_20min_power_w: 299.6, best_20min_hr_bpm: 178.2, peak_5s_hr_bpm: 186 }
    expect(evidenceText(ride, 'ride.ftp')).toBe('best 20 minutes 300 W')
    expect(evidenceText(ride, 'ride.threshold_hr')).toBe('best 20 minutes 178 bpm')
    expect(evidenceText(ride, 'ride.max_hr')).toBe('peak 186 bpm')
    expect(evidenceText({ ...none, best_3min_speed_mps: 4, best_20min_speed_mps: 1000 / 270 }, 'run.critical_speed'))
      .toBe('best 3 min 4:10 /km, 20 min 4:30 /km')
    expect(evidenceText(none, 'ride.ftp')).toBe('')
  })
})

it('the example in an empty field fits its key', () => {
  const keys: ThresholdKey[] = ['ride.ftp', 'run.critical_speed', 'swim.css', 'athlete.resting_hr', 'run.threshold_hr', 'swim.max_hr']
  expect(keys.map(exampleText)).toEqual(['250', '4:35', '1:52', '52', '172', '190'])
})

describe('a suggestion on top of a value he typed', () => {
  const keys = [values('ride.ftp', stored(230, null), stored(260, '2026-03-09', 2), { ...stored(270, '2026-03-16', 3), accepted: true })]
  const at = (since: string, back_dated = false) => replacedBy({ key: 'ride.ftp', since, back_dated }, keys)?.value ?? null

  it('names the one of the same day, which it replaces', () => {
    expect([at('2026-03-09'), at('2026-03-10'), at('2026-03-16'), at('2026-03-09', true)]).toEqual([260, null, null, null])
  })
})

it('nothing new names what waits further down', () => {
  expect(nothingText(0)).toBe('Nothing to suggest now. The app looks again every Monday.')
  expect(nothingText(1)).toBe('Nothing new now. One from your past workouts is further down. The app looks again every Monday.')
  expect(nothingText(9)).toBe('Nothing new now. 9 from your past workouts are further down. The app looks again every Monday.')
})

describe('a suggested resting heart rate', () => {
  const key = 'athlete.resting_hr' as const
  const guess: ThresholdValues[] = [{ ...values(key), in_force: { value: 60, source: 'assumed', confidence: 'low', since: null, back_dated: false } }]
  const own: ThresholdValues[] = [{ ...values(key, stored(48, null)), in_force: { value: 48, source: 'typed', confidence: 'high', since: null, back_dated: false } }]
  const hikes = [{ sport: 'walk_hike' as const, workouts: 10 }, { sport: 'run' as const, workouts: 1 }]

  it('takes the place of the app\'s guess, or of his own', () => {
    expect(insteadText({ key, in_force: null, step_before: null }, guess)).toBe('a first value, instead of the app\'s guess of 60 bpm')
    expect(insteadText({ key, in_force: 48, step_before: null }, own)).toBe('instead of your 48 bpm')
    expect(insteadText({ key, in_force: null, step_before: 56 }, guess))
      .toBe('a first value, instead of the app\'s guess of 60 bpm, after 56 bpm in the step before')
    expect(insteadText({ key: 'ride.ftp', in_force: null, step_before: null }, [values('ride.ftp')])).toBe('a first value: none is set')
  })

  it('says how many days it rests on and what they hold', () => {
    expect(daysText([{ day: '2026-03-02', bpm: 52 }, { day: '2026-03-03', bpm: 49 }, { day: '2026-03-10', bpm: 51 }]))
      .toBe('3 days, Mon 2 Mar 2026 to Tue 10 Mar 2026: 49 to 52 bpm')
    expect(daysText([{ day: '2026-03-02', bpm: 50 }, { day: '2026-03-03', bpm: 50 }])).toBe('2 days, Mon 2 Mar 2026 to Tue 3 Mar 2026: 50 bpm')
    expect(daysText([])).toBe('')
  })

  it('says whose load changes, and which way', () => {
    expect(reworksText({ key, value: 51, in_force: null, reworks: hikes }, guess)).toBe('Accepting it works out the load of 11 workouts again: '
      + 'the ones whose load comes from heart rate (walk or hike 10, run 1). The easy ones get more points than now, the hard ones hardly change. '
      + 'Every other workout keeps its load.')
    expect(reworksText({ key, value: 54, in_force: 48, reworks: [{ sport: 'run', workouts: 1 }] }, own)).toBe('Accepting it works out the load of '
      + '1 workout again: the ones whose load comes from heart rate (run 1). The easy ones get fewer points than now, the hard ones hardly change. '
      + 'Every other workout keeps its load.')
    expect(reworksText({ key, value: 51, in_force: null, reworks: [] }, guess)).toBe('No workout of that time has its load from heart rate, so no load changes now.')
    expect(reworksText({ key: 'ride.ftp', value: 260, in_force: 250, reworks: null }, [])).toBeNull()
  })

  it('doesn\'t claim that it takes the steps of the past away: they can be higher', () => {
    expect(hidesText(key)).toMatch(/start there, from the top\.$/)
    expect(hidesText('ride.ftp')).toMatch(/takes them off that list\.$/)
  })

  it('says why it is not there yet', () => {
    expect(filesText('read')).toBeNull()
    expect(filesText('reading')).toContain('still reading')
    expect(filesText('unread')).toContain('next update')
  })
})
