import { describe, expect, it } from 'vitest'
import type { Health, HealthEntry, HealthSide } from '../api/health'
import {
  QUESTIONS, activityRow, besides, buttonText, entryText, fitnessChange, fitnessNotes, partsText, pointsText, refusedText, sleepRow, typedNumber, typedRow, typedWhole,
  unansweredText, unbroken, unreadableText, unsaidText, weeksText, weightRow, yearAgoPoints, yearAgoText,
} from './healthText'

// Made up, all of it.
const SIDE: HealthSide = {
  day: '2026-12-20', total: null, parts_there: 1,
  activity: { points: 90, minutes: 130, weeks: 12, first: '2026-09-21', last: '2026-12-13', unknown: [], waiting: [] },
  sleep: { points: 100, minutes: 443, nights: 20, unreadable: 0 },
  weight: { state: 'there', points: 70, bmi: 25, kilograms: 81.04, day: '2026-12-17', height: 1, unreadable: 0 },
  typed: [],
}
const HEIGHT: HealthEntry = { id: 1, kind: 'height', day: '2026-12-01', readable: true, height: { centimetres: 180 } }
const entry = (more: Partial<HealthEntry>): HealthEntry => ({ id: 2, kind: 'food', day: '2026-12-01', readable: true, ...more })
const activity = (more: Partial<HealthSide['activity']>) => activityRow({ ...SIDE, activity: { ...SIDE.activity, ...more } })

describe('the two numbers', () => {
  it('says how many parts there are, and no total', () => {
    expect(partsText(5)).toBe('5 of 8 parts are there. The total shows when all eight are.')
    expect(partsText(1)).toBe('1 of 8 parts is there. The total shows when all eight are.')
    expect(pointsText(0)).toBe('0 of 100') // no points is a number, and not "none yet"
    expect(pointsText(null)).toBe('No points yet')
    expect(yearAgoText({ ...SIDE, day: '2025-12-20', parts_there: 3 })).toBe('A year ago: no total. 3 of 8 parts are known for Sat 20 Dec 2025.')
    expect(yearAgoText({ ...SIDE, day: '2025-12-20', total: 74, parts_there: 8 })).toBe('74 a year ago, on Sat 20 Dec 2025')
  })

  it('says nothing of a year ago while nothing at all is known of it', () => {
    const before: HealthSide = { ...SIDE, day: '2025-12-20', parts_there: 0, activity: { ...SIDE.activity, points: null } }
    expect([yearAgoText(before), yearAgoPoints('activity', before)]).toEqual([null, null])
    expect(yearAgoPoints('activity', { ...before, parts_there: 1 })).toBe('A year ago: not known') // another part is
    expect(yearAgoPoints('activity', SIDE)).toBe('A year ago: 90')
  })

  it('compares Fitness by the numbers it shows', () => {
    const fitness: Health['fitness'] = { today: 45.24, four_weeks_ago: 41.05, building_up: false, pending: false, outdated: false }
    const shown = (today: number | null, before: number | null) => fitnessChange({ ...fitness, today, four_weeks_ago: before })
    expect(shown(45.24, 41.04)).toBe('4.2 more than four weeks ago.')
    expect(shown(41.04, 45.24)).toBe('4.2 less than four weeks ago.')
    expect(shown(45.24, 45.16)).toBe('The same as four weeks ago.') // 45.2 and 45.2
    expect(shown(45.26, 45.24)).toBe('0.1 more than four weeks ago.') // 45.3 and 45.2
    expect(shown(45.2, null)).toBe('No number four weeks ago.')
    expect(shown(null, null)).toBeNull()
    expect(fitnessNotes(fitness)).toEqual([])
    expect(fitnessNotes({ ...fitness, pending: true, building_up: true })).toEqual([
      'Being worked out again: the number may still change.',
      'Still building up: the history behind it is under 126 days, too short to trust it yet.'])
    expect(fitnessNotes({ ...fitness, today: null, pending: true })).toEqual(['Being worked out.'])
    expect(fitnessNotes({ ...fitness, today: null, building_up: true })).toEqual(['No number yet: it comes once a workout is worked out.'])
  })
})

describe('the parts the app measures', () => {
  it('names the weeks it leaves out, those side by side as one', () => {
    expect(weeksText(['2026-09-21', '2026-09-28', '2026-12-07'])).toBe('21 Sept to 4 Oct and 7 Dec to 13 Dec')
    expect(activity({})).toEqual({
      value: '130 minutes a week', lines: ['Moving time of every sport, the average of the 12 weeks up to Sun 13 Dec 2026.'], asks: [] })
    expect(activity({ weeks: 9, unknown: ['2026-09-21', '2026-09-28'], waiting: ['2026-11-09'] }).lines).toEqual([
      'Moving time of every sport, the average of 9 of the 12 weeks up to Sun 13 Dec 2026.',
      'Left out, because the app can’t know whether you trained: 21 Sept to 4 Oct.',
      'Left out until the workouts are worked out: 9 Nov to 15 Nov.'])
  })

  it('says what is missing, never nought', () => {
    expect(activity({ minutes: null, points: null, weeks: 7, unknown: ['2026-09-21'] })).toMatchObject({
      value: null, asks: ['7 of the 12 weeks up to Sun 13 Dec 2026 are known, and it takes 8.'] })
    expect(activity({ minutes: 0, points: 0 }).value).toBe('0 minutes a week')
    expect(sleepRow(SIDE)).toEqual({ value: '7 h 23 min asleep a night', lines: ['The average of 20 nights in the 84 days up to Sun 20 Dec 2026.'], asks: [] })
    expect(sleepRow({ ...SIDE, sleep: { points: null, minutes: null, nights: 11, unreadable: 9 } })).toEqual({
      value: null, lines: [], asks: ['11 nights in the 84 days up to Sun 20 Dec 2026, and it takes 20.',
        '9 nights of your mat can’t be read, and aren’t counted. The settings say what to do.'] })
  })

  it('shows the BMI with what it comes from', () => {
    expect(weightRow(SIDE, [HEIGHT])).toEqual({ value: 'BMI 25.0', lines: ['81.0 kg, smoothed, on Thu 17 Dec 2026, and a height of 180 cm.'], asks: [] })
    const without = (more: Partial<HealthSide['weight']>) => weightRow({ ...SIDE, weight: { ...SIDE.weight, points: null, bmi: null, ...more } }, [])
    expect(without({ state: 'no_height', height: null })).toEqual({ value: null, lines: ['81.0 kg, smoothed, on Thu 17 Dec 2026.'], asks: ['Your height isn’t typed in yet.'] })
    expect(without({ state: 'no_weight', kilograms: null, day: null, height: null }).asks).toEqual(['No weight in the last 90 days.'])
    expect(without({ state: 'height_unreadable' }).asks).toEqual(['Your height can’t be read any more: type it in again.'])
  })
})

describe('a typed value', () => {
  it('is written as its row and the list show it', () => {
    const said = (more: Partial<HealthEntry>) => [entryText(entry(more)), besides(entry(more))]
    expect(said({ blood_pressure: { upper: 118, lower: 76, treated: true } })).toEqual(['118 / 76 mmHg', 'with medicine for it'])
    expect(said({ cholesterol: { unit: 'mmol_l', total: 5.2, hdl: 1.4, non_hdl: 3.8, treated: false } })).toEqual(['Non-HDL 3.80 mmol/l', 'total 5.20, less HDL 1.40'])
    expect(said({ cholesterol: { unit: 'mg_dl', total: null, hdl: null, non_hdl: 145, treated: false } })).toEqual(['Non-HDL 145 mg/dl', null])
    expect(said({ blood_sugar: { unit: 'percent', value: 5.65, shown: 5.7, diabetes: false } })).toEqual(['HbA1c 5.7 %', null]) // the points are those of 5.7
    expect(said({ blood_sugar: { unit: 'mmol_mol', value: 38, shown: 38, diabetes: true } })).toEqual(['HbA1c 38 mmol/mol', 'with diabetes'])
    expect(said({ smoking: { smoking: 'stopped', stopped_year: 2019, stopped_month: 6, smoke_at_home: true } })).toEqual(['Stopped in June 2019', 'somebody smokes at home'])
    expect(said({ food: { answers: [...Array<boolean>(12).fill(true), false, false, false, false] } })).toEqual(['12 of 16', null])
    expect(said({ readable: false })).toEqual([null, null])
  })

  it('has a button that says what it does', () => {
    expect((['height', 'food', 'cholesterol'] as const).map((kind) => [buttonText(kind, false), buttonText(kind, true)])).toEqual([
      ['Type in your height', 'Change your height'], ['Answer', 'Answer again'], ['Type in', 'Type in a new one']])
  })

  it('asks for a new one after a year, and never calls one that can’t be read missing', () => {
    const food = entry({ food: { answers: Array<boolean>(16).fill(true) } })
    const row = (state: HealthSide['typed'][number]['state'], shown = food) => typedRow({ part: 'food', state, points: null, entry: 2 }, [shown])
    expect(row('there')).toEqual({ value: '16 of 16', lines: ['Answered Tue 1 Dec 2026.'], asks: [] })
    expect(row('ask_again').asks).toEqual(['A year old or more. Is it still so? It counts until it is two years old.'])
    expect(row('too_old').asks).toEqual(['Two years old or more, so it no longer counts.'])
    expect(row('unreadable', { ...food, food: undefined, readable: false })).toMatchObject({ value: null, asks: ['It can’t be read any more: type it in again.'] })
    expect(typedRow({ part: 'blood_sugar', state: 'missing', points: null, entry: null }, [])).toEqual({ value: null, lines: [], asks: ['Not typed in yet.'] })
    expect(typedRow({ part: 'food', state: 'unreadable', points: null, entry: 2 }, [{ ...food, food: undefined, readable: false }], false).asks).toEqual(['It can’t be read without the key.'])
    expect(unreadableText([food])).toBeNull()
    const gone = { ...food, readable: false }
    expect(unreadableText([food, gone])).toContain('1 value you typed in can’t be read any more')
    expect(unreadableText([gone, gone])).toContain('2 values you typed in')
    expect(unreadableText([gone, food])).toBeNull() // typed in again
    // the old key is back: one typed in with the other key hides the older one
    expect(unreadableText([gone, gone])).not.toContain('older')
    expect(unreadableText([food, gone])).toContain('Or remove it in the list below: the older one, which can be read, counts again then.')
    expect(unreadableText([food, gone, gone])).toContain('Or remove them in the list below: the older one,')
    expect(unreadableText([food, gone, { ...gone, kind: 'height' }])).toContain('Where the list below has an older one that can be read')
  })
})

describe('what is typed', () => {
  it('reads a number with a point or a comma, two decimals at most', () => {
    expect(['5.2', ' 5,25 ', '5', ''].map(typedNumber)).toEqual([5.2, 5.25, 5, null])
    for (const wrong of ['5.255', '-5', '5.', '.5', '1e2', '5 2', 'NaN', '12345']) expect(typedNumber(wrong), wrong).toBeUndefined()
    expect(['120', '120.5', '120.0', ''].map(typedWhole)).toEqual([120, undefined, 120, null])
  })

  it('names the questions without an answer: no answer is not a "no"', () => {
    expect(unansweredText(QUESTIONS.map((_, n) => (n === 2 || n === 6 || n === 11 ? null : false)))).toBe('Not answered yet: 3, 7 and 12.')
    expect(unansweredText(QUESTIONS.map(() => false))).toBeNull()
  })

  it('has the sixteen questions, and one way to say a refusal', () => {
    expect(QUESTIONS).toHaveLength(16)
    expect(new Set(QUESTIONS).size).toBe(16)
    for (const question of QUESTIONS) {
      expect(question).toMatch(/\?/)
      expect(question, 'a number can be torn from its unit').not.toMatch(/\d /)
      if (/ml/.test(question) && !/wine/.test(question)) expect(question).toMatch(/cup/)
    }
    expect(QUESTIONS[1]).toBe('Green leafy vegetables: 7\u00a0portions a week or more? A portion is a cup raw (240\u00a0ml), or half a cup cooked.')
    expect(QUESTIONS[2]).toContain('A portion is half a cup (120\u00a0ml).')
    expect(refusedText('value_out_of_range', 'total', 'mg_dl')).toBe('In mg/dl, a number from 40 to 1,200.')
    expect(refusedText('value_out_of_range', 'total', 'mmol_l')).toBe('In mmol/l, a number from 1 to 30.')
    expect(refusedText('lower_not_under_upper', 'lower', null)).toBe('The lower number has to be under the upper one.')
  })

  it('says a refusal of a field that isn’t on the form too', () => {
    const refused = (field: string, type: string) => [{ loc: ['body', 'payload', 'cholesterol', field], type }]
    expect(unsaidText(refused('hdl', 'value_out_of_range'), ['total', 'hdl'], 'mg_dl')).toBeNull() // it is under the field
    expect(unsaidText(refused('day', 'day_refused'), [], null)).toBeNull() // every form has the day
    expect(unsaidText(refused('non_hdl', 'value_out_of_range'), ['total', 'hdl'], 'mg_dl')).toBe('In mg/dl, a number from 12 to 1,200.')
    expect(unsaidText(refused('treated', 'bool_type'), ['total', 'hdl'], 'mg_dl')).toBe('This can’t be stored.')
    expect(unsaidText(undefined, [], null)).toBe('This can’t be stored.')
  })

  it('keeps a number and its unit on one line', () => {
    expect(unbroken('81.0 kg, smoothed, on Thu 17 Dec 2026, and a height of 180 cm.')).toBe('81.0\u00a0kg, smoothed, on Thu 17 Dec 2026, and a height of 180\u00a0cm.')
    expect(unbroken('118 / 76 mmHg')).toBe('118\u00a0/\u00a076\u00a0mmHg')
    expect(['7 h 23 min asleep a night', 'HbA1c 5.7 %', 'Non-HDL 3.80 mmol/l'].map(unbroken)).toEqual([
      '7\u00a0h 23\u00a0min asleep a night', 'HbA1c 5.7\u00a0%', 'Non-HDL 3.80\u00a0mmol/l'])
  })
})
