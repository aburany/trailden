// The API's TypeScript types, made from the contract the server commits (web/openapi.json, phase A):
// src/api/openapi.ts. Run `npm run gen:types` after the contract changes; a test (src/api/openapi.test.ts)
// fails while the committed file is not what this makes.
import openapiTS, { astToString } from 'openapi-typescript'
import { readFile, writeFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'

export const CONTRACT = new URL('../../web/openapi.json', import.meta.url)
export const TYPES = new URL('../src/api/openapi.ts', import.meta.url)

const HEADER = `// Made by \`npm run gen:types\` from web/openapi.json (openapi-typescript). Do not edit: run it again.\n\n`

/** The text of src/api/openapi.ts for the contract as it is now. */
export async function typesText() {
  const schema = JSON.parse(await readFile(CONTRACT, 'utf8'))
  return HEADER + astToString(await openapiTS(schema))
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  await writeFile(TYPES, await typesText())
  console.log(`wrote ${fileURLToPath(TYPES)}`)
}
