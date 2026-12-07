/// <reference types="vitest/config" />
// The pages' build (step 7.0). The output is committed: web/src/trailden_web/frontend/, which Django serves
// (index.html as the shell, assets/ behind the login; web/README.md, "The built pages").
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'

const OUT_DIR = fileURLToPath(new URL('../web/src/trailden_web/frontend/', import.meta.url))
// The Django development server of web/README.md ("Running it on your own machine").
const DJANGO = 'http://127.0.0.1:8102'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // Nothing in public/: only /assets/ is served (the shell is a view, every other file a hashed asset).
  publicDir: false,
  build: {
    outDir: OUT_DIR,
    emptyOutDir: true, // outside Vite's root: emptied on purpose, so no stale file from an earlier build stays
    manifest: true, // .vite/manifest.json: Django's system check reads it
    sourcemap: false,
    // MapLibre alone is a megabyte (its own chunk, loaded only by a page with a map): don't warn about it.
    chunkSizeWarningLimit: 1200,
    // Vite's default names, "assets/<name>-<hash>.<ext>": the server's cache header trusts the hash.
  },
  server: {
    port: 5173,
    strictPort: true,
    proxy: { '/api': DJANGO, '/status': DJANGO },
  },
  test: {
    include: ['src/**/*.test.ts', 'scripts/**/*.test.mjs'],
    environment: 'node',
  },
})
