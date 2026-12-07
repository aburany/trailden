// The committed types are the contract's: run `npm run gen:types` after web/openapi.json changes.
import { readFile } from 'node:fs/promises'
import { describe, expect, it } from 'vitest'
import { TYPES, typesText } from '../../scripts/gen-types.mjs'

describe('the API types', () => {
  it('are made from the committed contract (npm run gen:types)', async () => {
    expect(await readFile(TYPES, 'utf8')).toBe(await typesText())
  })
})
