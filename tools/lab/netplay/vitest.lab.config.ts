// Runs the lab's own tests (never committed) with the app's module aliases.
// usage, from the app folder: npx vitest run --config cores-lab/vitest.lab.config.ts
import path from 'node:path'
import { defineConfig } from 'vitest/config'

const app = path.resolve(__dirname, '..')

export default defineConfig({
  root: app,
  resolve: {
    alias: {
      '@': path.resolve(app, 'src'),
      '@wasm': path.resolve(app, '../../emulator/cores/sg1/wasm/pkg'),
      '@wasm-snes1': path.resolve(app, '../../emulator/cores/snes1/wasm/pkg'),
      '@debugger-core': path.resolve(app, '../../emulator/debugger-core/src'),
    },
  },
  test: {
    include: ['cores-lab/**/*.lab.test.ts'],
    environment: 'node',
    testTimeout: 900_000,
    hookTimeout: 120_000,
  },
})
