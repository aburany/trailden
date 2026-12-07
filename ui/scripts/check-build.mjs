// A gate (step 7.0): the committed build is what the source builds, byte for byte. It builds into a temporary
// folder (the committed one is not touched) and compares every file. pytest runs it too, with `npm run
// typecheck` and `npm test` (web/tests/test_frontend_build.py, review of 7.0, M1); the Python tests there also
// check that the committed build is whole and tracked by git.
//
//   npm run check:build
import { spawnSync } from 'node:child_process'
import { mkdtemp, readdir, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

const UI = fileURLToPath(new URL('..', import.meta.url))
const COMMITTED = fileURLToPath(new URL('../../web/src/trailden_web/frontend/', import.meta.url))

async function files(root) {
  const out = new Map()
  async function walk(folder) {
    for (const entry of await readdir(folder, { withFileTypes: true })) {
      const path = join(folder, entry.name)
      if (entry.isDirectory()) await walk(path)
      else out.set(relative(root, path), await readFile(path))
    }
  }
  await walk(root)
  return out
}

const fresh = await mkdtemp(join(tmpdir(), 'trailden-build-'))
try {
  const build = spawnSync(join(UI, 'node_modules/.bin/vite'), ['build', '--outDir', fresh, '--emptyOutDir', '--logLevel', 'error'],
    { cwd: UI, encoding: 'utf8' })
  if (build.status !== 0) throw new Error(`the build failed:\n${build.stdout}\n${build.stderr}`)
  const [made, committed] = [await files(fresh), await files(COMMITTED)]
  const names = [...new Set([...made.keys(), ...committed.keys()])].sort()
  const differ = names.filter((name) => !made.has(name) || !committed.has(name) || !made.get(name).equals(committed.get(name)))
  if (differ.length > 0) {
    console.log('the committed build is not what the source builds: build it again (npm run build) and commit it')
    for (const name of differ) {
      console.log(`  ${made.has(name) ? (committed.has(name) ? 'differs' : 'not committed') : 'stale  '}  ${name}`)
    }
    process.exitCode = 1
  } else {
    console.log(`the committed build is what the source builds (${names.length} files, byte for byte)`)
  }
} finally {
  await rm(fresh, { recursive: true, force: true })
}
