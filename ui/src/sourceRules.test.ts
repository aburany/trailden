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
    // The app's pages, the workout page's map and charts, the form chart, the weight's and the sleep's chart, the progress charts and the heatmap's two maps (MapLibre and
    // ECharts in chunks of their own).
    expect(using(files, /\blazyPage\s*\(\s*\(\)\s*=>\s*import\(/)).toEqual(['App.tsx', 'pages/Fitness.tsx', 'pages/Heatmap.tsx', 'pages/Progress.tsx', 'pages/Sleep.tsx', 'pages/Weight.tsx', 'pages/Workout.tsx'])
  })

  // Review of 7c, C1: every observer of a query keeps its own poll timer, so only the frame (useFreshness, in
  // api/freshness.ts) observes the freshness query with its poll; a page reads it through useFreshnessAnswer.
  it('observes the freshness query with its poll only in api/freshness.ts', async () => {
    const files = await sources()
    expect(using(files, /\bfreshnessQuery\b/)).toEqual(['api/freshness.ts'])
    expect(using(files, /\buseFreshnessAnswer\s*\(/)).toEqual(
      ['api/freshness.ts', 'api/workout.ts', 'pages/Fitness.tsx', 'pages/Records.tsx', 'pages/Workout.tsx'])
  })

  // Page fixes, C4: a page's data is asked through `ask` (api/freshness.ts), so asking again for an answer the page
  // shows never reloads the tab. Only the client itself (the token of an unsafe call) and the frame's poll ask by hand.
  it('asks for its data only through api/freshness.ts', async () => {
    const files = await sources()
    expect(using(files, /\brequest(<[^(]*>)?\(\s*'GET'/)).toEqual(['api/client.ts', 'api/freshness.ts'])
  })

  // One word for one thing, on every page (ui/README.md, "Words"; review report B, B14): the old words don't come back.
  // The page Thresholds isn't read here: its texts have their own list.
  it('says each thing with its one word', async () => {
    const old: [string, RegExp, string[]][] = [
      ['Moving time, not "Time"', /name: 'Time'|'Time',|>\s*Time\s*</, ['chart/WorkoutCharts.tsx']], // its axis: time or distance
      ['Moving time, not "time in motion"', /time in motion/i, []],
      ['"Load 169", not "169 load"', /\}\s*load\b/, []],
      ['ranges: 3 months, Year, All', /label: '(Everything|A year|All time|Three months|1 year)'/, []],
      ['a place then: "was 2nd"', /at the time\b/, []],
    ]
    const files = new Map([...await sources()].filter(([name]) => !/threshold/i.test(name) && name !== 'api/openapi.ts')
      .map(([name, text]) => [name, text.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '')]))
    for (const [rule, pattern, allowed] of old) expect(using(files, pattern), rule).toEqual(allowed)
  })

  // Ákos (7c): form is shown as it is stored, next to its usual level: no shaded zone, no band, no word of risk
  // (the engine's list, tests/test_fitness_rows.py, and step 7c's "optimal" and "overreaching"). Read from what
  // the form chart's files say and show (their code and their text), not from their comments.
  it('says no word of risk on the form chart', async () => {
    const files = await sources()
    const chart = ['api/fitness.ts', 'chart/FitnessChart.tsx', 'chart/colours.ts', 'chart/fitnessSeries.ts',
      'pages/Fitness.tsx', 'pages/FitnessDayPanel.tsx', 'fitnessNumbers.ts',
      // And Home, which shows the same numbers and this week next to the usual one: no verdict on either.
      'pages/Home.tsx', 'pages/HomeWeek.tsx', 'pages/HomeCards.tsx', 'pages/homeCardsText.ts', 'pages/HomeFitness.tsx', 'pages/homeText.ts', 'chart/smallLine.ts']
    const words = ['acwr', 'acute', 'chronic', 'ratio', 'risk', 'injur', 'danger', 'overtrain', 'overreach', 'optimal',
      'zone', 'band']
    for (const name of chart) {
      const text = files.get(name)
      expect(text, name).toBeDefined()
      const said = (text ?? '').replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '').toLowerCase()
      // At the start of a word: "decoration" holds "ratio".
      expect(words.filter((word) => new RegExp(`\\b${word}`).test(said)), name).toEqual([])
    }
  })
})
