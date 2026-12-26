import { describe, expect, it } from 'vitest'
import { ApiError, ServerUnreachable } from '../api/client'
import { fieldErrors, isFormProblem, nameHint, ratingHint, rpeOf, rpeText, saveProblemText } from './editFields'

describe('the edit form', () => {
  it('sends the RPE as a number, a decimal comma too; anything else as text for the server to refuse', () => {
    expect(['', '  ', '7', ' 7.5 ', '7,5', '10', '0,25'].map(rpeOf)).toEqual([null, null, 7, 7.5, 7.5, 10, 0.25])
    expect(['seven', '7,5,1', ',5', '7,', '1.234,5'].map(rpeOf)).toEqual(['seven', '7,5,1', ',5', '7,', '1.234,5'])
    expect([rpeText(null), rpeText(7.5)]).toEqual(['', '7.5'])
  })

  it('shows a refusal under its field, and one that names no field as a problem of the form', () => {
    const under = new ApiError(422, 'invalid_request', [{ loc: ['body', 'rpe'], type: 'less_than_equal' }])
    expect(fieldErrors(under)).toEqual({ rpe: 'less_than_equal' })
    expect(isFormProblem(under)).toBe(false)
    // A 422 whose loc names no field of the form (an unknown field: the server leaves its name out).
    const nowhere = new ApiError(422, 'invalid_request', [{ loc: ['body'], type: 'extra_forbidden' }])
    expect(fieldErrors(nowhere)).toEqual({})
    expect(isFormProblem(nowhere)).toBe(true)
    for (const error of [new ApiError(409, 'busy'), new ApiError(500, 'internal_error'), new ServerUnreachable('x')]) {
      expect(isFormProblem(error)).toBe(true)
    }
    expect(isFormProblem(null)).toBe(false)
  })

  it('says what a refusal of the whole save means, by its code', () => {
    expect(saveProblemText(new ApiError(409, 'busy'))).toMatch(/try again in a moment/i)
    expect(saveProblemText(new ApiError(409, 'streams_missing'))).toMatch(/nothing was saved/)
    expect(saveProblemText(new ApiError(500, 'internal_error'))).toBeNull()
    expect(saveProblemText(new ServerUnreachable('x'))).toBeNull()
  })
})

describe('what an empty field means (page fixes, S2 and S3)', () => {
  it('names the title the workout came with, and the sport\'s own name only without one', () => {
    const title = { source_name: 'Made-up title', edit: { name: '' } }
    expect(nameHint(title)).toEqual({ placeholder: 'Made-up title', text: 'Empty: the title it came with.' })
    // His own name hides the title: the words show it.
    expect(nameHint({ ...title, edit: { name: 'Mine' } })).toEqual({
      placeholder: 'Made-up title', text: 'Empty: the title it came with, “Made-up title”.' })
    expect(nameHint({ source_name: '', edit: { name: '' } })).toEqual({ placeholder: undefined, text: 'Empty: the sport\'s own name.' })
    expect(nameHint({ source_name: '', edit: { name: 'Mine' } }).text).toBe('Empty: the sport\'s own name.')
  })

  it('names the list\'s rating, and says what the load uses without one', () => {
    const of = (has_file: boolean, perceived_exertion: number | null) =>
      ratingHint({ workout: { has_file }, as_recorded: { perceived_exertion } })
    expect(of(false, 7)).toEqual({ placeholder: '7', text: 'Empty: the list\'s rating, 7. The load comes from it.' })
    expect(of(false, 6.5).placeholder).toBe('6.5')
    expect(of(false, null)).toEqual({ placeholder: undefined, text: 'Empty: no rating. The load then comes from the time alone.' })
    expect(of(true, null)).toEqual({ placeholder: undefined,
      text: 'Empty: no rating. Only a strength session\'s load comes from it, and without one from the time alone.' })
  })
})
