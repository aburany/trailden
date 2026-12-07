// Two rules of the pages' code, read from the files (review of 7.0):
// - a day is never a local `Date`: `new Date(` only in format/units.ts, the one place days and numbers become
//   text (the browser's zone is wrong on a trip, and the server says what a day is);
// - a page file is loaded only through lazyPage.ts, which knows about the reload guard (no error screen flashes
//   while the page reloads after an update).
// Test files are left out: they may build a Date to check one.
import { readdir, readFile } from 'node:fs/promises'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const SRC = fileURLToPath(new URL('.', import.meta.url))

async function sources(): Promise<Map<string, string>> {
  const found = new Map<string, string>()
  async function walk(folder: string): Promise<void> {
    for (const entry of await readdir(folder, { withFileTypes: true })) {
      const path = join(folder, entry.name)
      if (entry.isDirectory()) await walk(path)
      else if (/\.tsx?$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name)) {
        found.set(relative(SRC, path), await readFile(path, 'utf8'))
      }
    }
  }
  await walk(SRC)
  return found
}

function using(files: Map<string, string>, pattern: RegExp): string[] {
  return [...files].filter(([, text]) => pattern.test(text)).map(([name]) => name).sort()
}

describe('the pages\' code', () => {
  it('makes a Date only in format/units.ts', async () => {
    const files = await sources()
    expect(files.size).toBeGreaterThan(10) // it read the folder
    expect(using(files, /\bnew\s+Date\s*\(/)).toEqual(['format/units.ts'])
  })

  it('loads a page file only through lazyPage.ts', async () => {
    const files = await sources()
    expect(using(files, /\blazy\s*\(/)).toEqual(['lazyPage.ts'])
    // The app's pages, and the workout page's map (MapLibre in a chunk of its own).
    expect(using(files, /\blazyPage\s*\(\s*\(\)\s*=>\s*import\(/)).toEqual(['App.tsx', 'pages/Workout.tsx'])
  })
})
