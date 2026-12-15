// Runs the same game in Node and in the browsers Playwright has, and says
// whether every engine noted the same machine, picture and sound.
//
// usage, from a folder where the `playwright` package resolves:
//   RL_HOST_WEB=<folder> node compare.mjs <module.mjs> <game file> [--system <file>]...
//        [--frames N] [--every N] [--seed N] [--browsers chromium,webkit,firefox]
import { createServer } from 'node:http'
import { createReadStream, readFileSync, statSync } from 'node:fs'
import { createRequire } from 'node:module'
import { basename, dirname, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const args = process.argv.slice(2)
const VALUED = new Set(['--system', '--frames', '--every', '--seed', '--browsers'])
const positional = args.filter((a, i) => !a.startsWith('--') && !VALUED.has(args[i - 1]))
const every = (name) => args.flatMap((a, i) => (a === `--${name}` ? [args[i + 1]] : []))
const [modulePath, gamePath] = positional.map((p) => resolve(p))
const systemFiles = every('system').map((p) => resolve(p))
const plan = {
  name: basename(gamePath),
  files: systemFiles.map((p) => basename(p)),
  frames: Number(every('frames')[0] ?? '3000'),
  every: Number(every('every')[0] ?? '100'),
  seed: Number(every('seed')[0] ?? '1'),
}
const browsers = (every('browsers')[0] ?? 'chromium,webkit').split(',').filter(Boolean)
const hostWeb = resolve(process.env.RL_HOST_WEB ?? '../libretrolab/host/web')

// ---- Node ---------------------------------------------------------------------
const { HostedCore } = await import(pathToFileURL(resolve(hostWeb, 'hosted-core.mjs')).href)
const { trace } = await import(pathToFileURL(resolve(here, 'trace.mjs')).href)
const { default: createModule } = await import(pathToFileURL(modulePath).href)
const files = Object.fromEntries(systemFiles.map((p) => [basename(p), new Uint8Array(readFileSync(p))]))
const results = { node: await trace({ HostedCore, createModule, game: new Uint8Array(readFileSync(gamePath)), name: plan.name, files, frames: plan.frames, every: plan.every, seed: plan.seed }) }
console.log(`${results.node.info}, ${plan.name}: ${plan.frames} frames, a note every ${plan.every}`)
console.log(`  node ${process.version}: ${results.node.frameMs.toFixed(3)} ms a frame (the whole run ${(results.node.wholeMs / 1000).toFixed(1)} s)`)

// ---- the browsers ---------------------------------------------------------------
const served = {
  '/': [resolve(here, 'page.html'), 'text/html'],
  '/trace.mjs': [resolve(here, 'trace.mjs'), 'text/javascript'],
  '/hosted-core.mjs': [resolve(hostWeb, 'hosted-core.mjs'), 'text/javascript'],
  '/module.mjs': [modulePath, 'text/javascript'],
  [`/${basename(modulePath).replace(/\.mjs$/, '.wasm')}`]: [modulePath.replace(/\.mjs$/, '.wasm'), 'application/wasm'],
  '/game': [gamePath, 'application/octet-stream'],
}
for (const path of systemFiles) served[`/system/${encodeURIComponent(basename(path))}`] = [path, 'application/octet-stream']
const server = createServer((request, response) => {
  const url = request.url.split('?')[0]
  if (url === '/plan.json') {
    response.writeHead(200, { 'content-type': 'application/json' })
    response.end(JSON.stringify(plan))
    return
  }
  const entry = served[url]
  if (!entry) { response.writeHead(404); response.end(); return }
  response.writeHead(200, { 'content-type': entry[1], 'content-length': statSync(entry[0]).size })
  createReadStream(entry[0]).pipe(response)
})
await new Promise((done) => server.listen(0, '127.0.0.1', done))
const address = `http://127.0.0.1:${server.address().port}/`

const require = createRequire(resolve(process.cwd(), 'package.json'))
const playwright = require('playwright')
for (const name of browsers) {
  let browser
  try {
    browser = await playwright[name].launch({ headless: true })
    const version = browser.version()
    const page = await browser.newPage()
    await page.goto(address, { waitUntil: 'load' })
    await page.waitForFunction(() => window.__result !== undefined, null, { timeout: 900_000 })
    const result = await page.evaluate(() => window.__result)
    if (result.error) throw new Error(result.error)
    results[name] = result
    console.log(`  ${name} ${version}: ${result.frameMs.toFixed(3)} ms a frame (the whole run ${(result.wholeMs / 1000).toFixed(1)} s)`)
  } catch (error) {
    console.log(`  ${name}: did not run: ${String(error.message || error).split('\n')[0]}`)
  } finally {
    await browser?.close()
  }
}
server.close()

// ---- the comparison -------------------------------------------------------------
const names = Object.keys(results)
let agree = true
for (const name of names.slice(1)) {
  const mine = results[name].notes
  const theirs = results.node.notes
  const first = mine.findIndex((note, index) => note !== theirs[index])
  if (first < 0 && mine.length === theirs.length) continue
  agree = false
  console.log(`  ${name} differs from node, first at: ${mine[first] ?? '(no note)'}\n      against: ${theirs[first] ?? '(no note)'}`)
}
console.log(agree && names.length > 1
  ? `the ${names.length} engines noted the same machine, picture and sound at all ${results.node.notes.length} points`
  : names.length > 1 ? 'the engines do NOT agree' : 'no browser ran')
process.exit(agree && names.length > 1 ? 0 : 1)
