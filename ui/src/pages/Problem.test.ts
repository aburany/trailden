// The words of a save without an answer: "not saved" only when that is certain. A save whose answer got lost on its
// way is stored all the same, and a second press on a list can hit another row than the one he saw.
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { ServerUnreachable } from '../api/client'
import { SaveProblem } from './Problem'

function words(error: ServerUnreachable, shows: string | null = null): string {
  return renderToStaticMarkup(createElement(SaveProblem, { error, shows })).replace(/<[^>]+>/g, '').replaceAll('&#x27;', "'")
}

describe('a save without an answer', () => {
  it('is "not saved" for an expired login only', () => {
    expect(words(new ServerUnreachable('login', { login: true }))).toMatch(/^Not saved: your login ran out\./)
    for (const error of [new ServerUnreachable('HTTP 502'), new ServerUnreachable('offline', { offline: true })]) {
      expect(words(error)).toContain('may not be saved')
      expect(words(error)).toContain('Press Save again')
      expect(words(error)).not.toContain('Not saved')
    }
  })

  it('points to the list for a button there, and never says to press it again', () => {
    for (const error of [new ServerUnreachable('HTTP 502'), new ServerUnreachable('offline', { offline: true })]) {
      expect(words(error, 'the list shows')).toContain('Once this page can refresh, the list shows what is stored: look there first.')
      expect(words(error, 'the list shows')).not.toMatch(/[Pp]ress/)
    }
  })
})
