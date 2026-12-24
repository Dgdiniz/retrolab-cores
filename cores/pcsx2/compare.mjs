#!/usr/bin/env node
// Compares two builds of the PlayStation 2's emulator with one game, as
// tools/update/compare_builds.mjs does for a libretro core. This one is not a
// libretro core, so its own functions (pcsx2web_*) start it here.
//
// usage: node compare.mjs <folder of the build in use> <folder of the new one> <disc>
//          --system <the console's BIOS> [--state <a savestate>]... [--frames N] [--after N]
//          [--option Section/Key=value]... [--out <dir>] [--browser "<command>"] [--limit <seconds>]
//
// The folders are the ones tools/build/build_core.py writes. The builds run
// in a page this command serves, in the browser --browser opens (a command,
// given the address last) or in whichever browser opens the address it
// prints. That browser needs WebGPU and a graphics card to draw as players
// see it.
//
// No button is pressed. The console runs in threads of its own, which take a
// press a frame sooner or later from one run to the next, and after that two
// runs are two games. What is compared comes out the same every time:
//
//   - the console's start and the game's opening, --frames of them (3600);
//   - what follows a savestate of the build in use, --after frames of it
//     (600): one made as the opening ends, and each --state, which is how a
//     game is compared from inside. The new build has to open them.
//
// The build in use runs each of them twice. Where it does not repeat itself,
// a difference says nothing about the new one, and the lines say so.
//
// With --out it writes result.json and pictures.png: the pictures of both
// builds at the same frames, the one in use on the left.
//
// SPDX-License-Identifier: MIT
import { spawn } from 'node:child_process'
import { createReadStream, mkdirSync, readFileSync, statSync, writeFileSync } from 'node:fs'
import http from 'node:http'
import { basename, extname, join, normalize, resolve } from 'node:path'

const args = process.argv.slice(2)
const every = (name) => args.flatMap((a, i) => (a === `--${name}` ? [args[i + 1]] : []))
const option = (name, fallback) => every(name).at(-1) ?? fallback
const positional = args.filter((a, i) => !a.startsWith('--') && !(args[i - 1] ?? '').startsWith('--'))
if (positional.length !== 3 || !option('system')) {
  console.error('usage: node compare.mjs <folder of the build in use> <folder of the new one> <disc> --system <BIOS> [--state F]... [--frames N] [--after N] [--option K=V]... [--out DIR] [--browser CMD] [--limit S]')
  process.exit(2)
}
const [olderDir, newerDir, disc] = positional.map((path) => resolve(path))
const reports = [olderDir, newerDir].map((folder) => JSON.parse(readFileSync(join(folder, 'report.json'), 'utf8')))
// A word may name the file's place in a system folder first (name=path): this console has one BIOS and no folder.
const bios = resolve(option('system').replace(/^[^/]*=/, ''))
const states = every('state').map((path) => resolve(path))
const input = {
  bios: basename(bios),
  disc: `game${extname(disc).toLowerCase() || '.iso'}`,
  states: states.map((path) => basename(path)),
  frames: Number(option('frames', '3600')),
  after: Number(option('after', '600')),
  options: every('option'),
}

// ---- in the page --------------------------------------------------------------

/** What the page runs. It is written here as a function to be read as one, and sent as its text. */
async function page() {
  const sleep = (ms) => new Promise((done) => setTimeout(done, ms))
  const bytes = async (address) => {
    const answer = await fetch(address)
    if (!answer.ok) throw new Error(`${address} answered ${answer.status}`)
    return new Uint8Array(await answer.arrayBuffer())
  }
  const send = (path, body) => fetch(path, { method: 'POST', body })
  const tell = (words) => void send('/told', words)
  const RUNNING = 2
  const FAILED = 4
  const RECORDS = 8192
  const FIELDS = 12

  /**
   * One run of a build, in a frame of its own: the module cannot be taken
   * down, and goes with the frame. Gives the pictures at the frames asked
   * for, how long a frame took, what it said, and a state made at the end.
   */
  async function run(which, { frames, moments, state = null, keepState = false }) {
    const frame = document.createElement('iframe')
    frame.style.cssText = 'position:fixed;width:1px;height:1px;border:0;opacity:0'
    document.body.append(frame)
    const inside = frame.contentWindow
    const said = []
    let failed = null
    let reader = null
    const fail = (what) => { failed ??= String(what?.message ?? what) }
    inside.addEventListener('error', (event) => fail(event.message))
    inside.addEventListener('unhandledrejection', (event) => fail(event.reason))
    try {
      const m = await new Promise((done, refuse) => {
        inside.Module = {
          arguments: ['-unlimited', ...input.options.flatMap((pair) => ['-set', pair])],
          locateFile: (file) => `${location.origin}/${which}/${file}`,
          print: () => {},
          printErr: (line) => said.push(line),
          tstFramePort: (port) => { port.onmessage = ({ data }) => data?.bitmap?.close() },
          tstGpuFallback: () => fail('it gave up the graphics card'),
          tstGpuMode: () => {},
          onAbort: (what) => { fail(what); refuse(new Error(String(what))) },
          onRuntimeInitialized: () => done(inside.Module),
        }
        const script = inside.document.createElement('script')
        script.src = `/${which}/pcsx2-wasm.js`
        script.onerror = () => refuse(new Error('its script did not load'))
        inside.document.head.append(script)
      })
      for (const folder of ['/bios', '/disc', '/memcards', '/states']) if (!m.FS.analyzePath(folder).exists) m.FS.mkdir(folder)
      m.FS.writeFile(`/bios/${input.bios}`, biosBytes)
      // A new card is all bytes 0xFF, and the game or the console formats it.
      m.FS.writeFile('/memcards/slot1.ps2', new Uint8Array(8650752).fill(0xff))
      m.FS.writeFile(`/disc/${input.disc}`, new Uint8Array(0))
      if (state) {
        m.FS.writeFile('/states/start.p2s', state)
        if (m.ccall('pcsx2web_set_boot_state', 'number', ['string'], ['/states/start.p2s']) !== 0) throw new Error('it does not take the state')
      }
      reader = new inside.Worker(`/${which}/disc-worker.js`)
      const ask = (message) => new Promise((done, refuse) => {
        reader.onmessage = ({ data }) => { if (data?.type === 'reply') data.ok ? done() : refuse(new Error(`the disc: ${data.error?.message ?? 'no words'}`)) }
        reader.postMessage({ ...message, id: 1 })
      })
      await ask({ type: 'attach', memory: m.wasmMemory, block: m._pcsx2web_disc_block() >>> 0 })
      await ask({ type: 'open', url: `${location.origin}/disc`, name: input.disc })
      m._pcsx2web_surface_size(640, 480, 1)
      m.ccall('pcsx2web_memcard', 'number', ['number', 'string', 'number'], [0, 'slot1.ps2', 1])
      if (m.ccall('pcsx2web_boot_disc', 'number', ['string', 'string', 'number'], [input.bios, `/disc/${input.disc}`, 0]) !== 0) throw new Error('it refused to start')

      const at = () => m._pcsx2web_vsync_count() >>> 0
      const until = async (n) => {
        while (at() < n) {
          if (failed) throw new Error(failed)
          if (m._pcsx2web_state() === FAILED) throw new Error('the console did not start')
          await sleep(4)
        }
      }
      const pictures = []
      for (const moment of moments) {
        const path = `/snapshots/frame-${moment}.png`
        m._pcsx2web_test_snapshot(moment)
        await until(moment + 2)
        // Its thread writes the file as it packs it: it is whole once it holds the last part of a PNG.
        let png = null
        for (let i = 0; i < 500 && !png; i++) {
          const found = m.FS.analyzePath(path).exists ? m.FS.readFile(path) : null
          if (found && found.length > 60 && String.fromCharCode(...found.subarray(-8, -4)) === 'IEND') png = found
          else await sleep(10)
        }
        if (!png) throw new Error(`no picture of frame ${moment} came`)
        pictures.push({ frame: moment, png })
      }
      await until(frames)
      const words = new Float64Array(m.wasmMemory.buffer, m._pcsx2web_perf_ring() >>> 0, RECORDS * FIELDS)
      const written = m._pcsx2web_perf_written() >>> 0
      const row = (n) => words.subarray((n % RECORDS) * FIELDS, (n % RECORDS) * FIELDS + FIELDS)
      // The first quarter compiles the game's code: what a frame takes is measured after it.
      const [from, to] = [row(Math.max(written - RECORDS + 1, Math.floor(written / 4))), row(written - 1)]
      const each = (field) => (to[field] - from[field]) / (to[0] - from[0])
      const cost = { ee: each(2), gs: each(3), vu1: each(4), percent: 100000 / each(1) / to[8] }
      let made = null
      if (keepState) {
        const before = m._pcsx2web_state_result() >>> 1
        if (m.ccall('pcsx2web_save_state', 'number', ['string'], ['/states/end.p2s']) !== 0) throw new Error('it does not make a state')
        while (m._pcsx2web_state_result() >>> 1 === before) await sleep(20)
        if (!(m._pcsx2web_state_result() & 1)) throw new Error('making a state failed')
        made = m.FS.readFile('/states/end.p2s')
      }
      if (m._pcsx2web_state() === RUNNING) m._pcsx2web_stop()
      return { pictures, cost, said, made }
    } catch (error) {
      return { stopped: String(error?.message ?? error), pictures: [], said }
    } finally {
      reader?.terminate()
      frame.remove()
      await sleep(500)
    }
  }

  const dotsOf = async (png) => {
    const bitmap = await createImageBitmap(new Blob([png]))
    const surface = new OffscreenCanvas(bitmap.width, bitmap.height).getContext('2d', { willReadFrequently: true })
    surface.drawImage(bitmap, 0, 0)
    return { bitmap, data: surface.getImageData(0, 0, bitmap.width, bitmap.height).data }
  }
  /** How much of a picture differs from another: the share of its dots, and the largest difference in a colour. */
  const apart = (a, b) => {
    if (a.data.length !== b.data.length) return { share: 1, most: 255 }
    let count = 0
    let most = 0
    for (let i = 0; i < a.data.length; i += 4) {
      const d = Math.max(Math.abs(a.data[i] - b.data[i]), Math.abs(a.data[i + 1] - b.data[i + 1]), Math.abs(a.data[i + 2] - b.data[i + 2]))
      if (d) count++
      if (d > most) most = d
    }
    return { share: (4 * count) / a.data.length, most }
  }

  const input = await (await fetch('/input.json')).json()
  const biosBytes = await bytes('/bios')
  const parts = []
  const rows = []
  /** One stretch on both builds, the one in use twice. */
  async function compare(name, asked) {
    const moments = [0.2, 0.45, 0.7, 0.95].map((share) => Math.round(asked.frames * share))
    const runs = []
    for (const [which, words] of [['older', 'the build in use'], ['older', 'the build in use again'], ['newer', 'the new build']]) {
      tell(`${name}: ${words}`)
      runs.push(await run(which, { ...asked, moments, keepState: asked.keepState && !runs.length }))
      if (runs.at(-1).stopped) break
    }
    const [first, again, newer] = runs
    const part = { name, stopped: null, moments: [], cost: null, newWords: [] }
    parts.push(part)
    if (runs.at(-1).stopped) {
      part.stopped = { which: runs.length === 3 ? 'newer' : 'older', words: runs.at(-1).stopped }
      return first.made
    }
    for (const [i, { frame, png }] of first.pictures.entries()) {
      const [a, b, c] = await Promise.all([png, again.pictures[i].png, newer.pictures[i].png].map(dotsOf))
      part.moments.push({ frame, repeats: apart(a, b).share === 0, ...apart(a, c) })
      rows.push([a.bitmap, c.bitmap])
    }
    part.cost = { older: again.cost, newer: newer.cost }
    const bare = (line) => line.replace(/\x1b\[[0-9;]*m/g, '').replace(/^\[PCSX2\]\s*/, '').replace(/^\[\s*[\d.]+\]\s*/, '').trim()
    const known = new Set([...first.said, ...again.said].map(bare))
    part.newWords = [...new Set(newer.said.map(bare))].filter((line) => line && !known.has(line)).slice(0, 5)
    return first.made
  }

  const made = await compare('from the start', { frames: input.frames, keepState: true })
  if (made) await compare('from a state made there', { frames: input.after, state: made })
  for (const [i, name] of input.states.entries()) await compare(`from ${name}`, { frames: input.after, state: await bytes(`/state/${i}`) })

  if (rows.length) {
    const GAP = 8
    const left = Math.max(...rows.map(([a]) => a.width))
    const surface = new OffscreenCanvas(left + GAP + Math.max(...rows.map(([, b]) => b.width)), rows.reduce((sum, [a, b]) => sum + Math.max(a.height, b.height) + GAP, -GAP))
    const drawing = surface.getContext('2d')
    drawing.fillStyle = '#303030'
    drawing.fillRect(0, 0, surface.width, surface.height)
    let top = 0
    for (const [a, b] of rows) {
      drawing.drawImage(a, 0, top)
      drawing.drawImage(b, left + GAP, top)
      top += Math.max(a.height, b.height) + GAP
    }
    await send('/pictures', await surface.convertToBlob({ type: 'image/png' }))
  }
  const adapter = await navigator.gpu?.requestAdapter()
  await send('/result', JSON.stringify({ parts, browser: navigator.userAgent, card: adapter ? `${adapter.info.vendor} ${adapter.info.architecture}`.trim() : 'none' }))
}

const PAGE = `<!doctype html><meta charset="utf-8"><title>Two builds side by side</title><p>Comparing two builds.</p>
<script type="module">
(${page})().catch((error) => fetch('/failed', { method: 'POST', body: String(error?.stack ?? error) }))
  .finally(() => { document.querySelector('p').textContent = 'Done: this page can be closed.' })
</script>`

// ---- the server ---------------------------------------------------------------

const TYPES = { '.js': 'text/javascript', '.wasm': 'application/wasm', '.json': 'application/json' }
const HEADERS = {
  'cache-control': 'no-store', 'cross-origin-opener-policy': 'same-origin',
  'cross-origin-embedder-policy': 'require-corp', 'cross-origin-resource-policy': 'same-origin',
}

function bodyOf(request) {
  return new Promise((done, failed) => {
    const parts = []
    request.on('data', (part) => parts.push(part))
    request.on('end', () => done(Buffer.concat(parts)))
    request.on('error', failed)
  })
}

/** A file, whole or in the piece the request names: the disc is read in pieces. */
function sendFile(request, response, file) {
  const { size } = statSync(file)
  const head = { ...HEADERS, 'content-type': TYPES[extname(file)] ?? 'application/octet-stream', 'accept-ranges': 'bytes' }
  const asked = /^bytes=(\d+)-(\d*)$/.exec(request.headers.range ?? '')
  const start = asked ? Number(asked[1]) : 0
  const end = Math.min(asked?.[2] ? Number(asked[2]) : size - 1, size - 1)
  if (asked && start >= size) return response.writeHead(416, { ...HEADERS, 'content-range': `bytes */${size}` }).end()
  response.writeHead(asked ? 206 : 200, { ...head, 'content-length': end - start + 1, ...(asked ? { 'content-range': `bytes ${start}-${end}/${size}` } : {}) })
  createReadStream(file, { start, end }).pipe(response)
}

async function inPage() {
  const folders = { older: olderDir, newer: newerDir }
  const limit = Number(option('limit', '180')) * 1000
  const started = performance.now()
  let pictures = null
  let settle
  let timer
  const answered = new Promise((done, failed) => { settle = { done, failed } })
  const heard = () => { clearTimeout(timer); timer = setTimeout(() => settle.failed(new Error(`the comparison said nothing for ${limit / 1000} s`)), limit) }
  heard()
  const server = http.createServer(async (request, response) => {
    const path = decodeURIComponent(new URL(request.url, 'http://here').pathname)
    try {
      if (request.method === 'POST') {
        const body = await bodyOf(request)
        response.writeHead(204, HEADERS).end()
        heard()
        if (path === '/told') console.error(`  [${((performance.now() - started) / 1000).toFixed(0)} s] ${body.toString('utf8')}`)
        else if (path === '/pictures') pictures = body
        else if (path === '/result') settle.done(JSON.parse(body.toString('utf8')))
        else if (path === '/failed') settle.failed(new Error(body.toString('utf8')))
        return
      }
      if (path === '/') return response.writeHead(200, { ...HEADERS, 'content-type': 'text/html; charset=utf-8' }).end(PAGE)
      if (path === '/input.json') return response.writeHead(200, { ...HEADERS, 'content-type': 'application/json' }).end(JSON.stringify(input))
      if (path === '/bios') return sendFile(request, response, bios)
      if (path === '/disc') return sendFile(request, response, disc)
      const [, folder, ...rest] = path.split('/')
      if (folder === 'state') return sendFile(request, response, states[Number(rest[0])])
      const file = normalize(rest.join('/'))
      if (!folders[folder] || file.startsWith('..')) throw new Error('no such file')
      sendFile(request, response, join(folders[folder], file))
    } catch {
      if (!response.headersSent) response.writeHead(404, HEADERS)
      response.end()
    }
  })
  await new Promise((done) => server.listen(0, '0.0.0.0', done))
  const address = `http://localhost:${server.address().port}/`
  let close = async () => {}
  if (option('browser')) {
    const [command, ...rest] = option('browser').split(' ').filter(Boolean)
    const child = spawn(command, [...rest, address], { stdio: ['ignore', 'inherit', 'inherit'] })
    child.on('exit', (code) => { if (code) settle.failed(new Error(`the browser's command ended with ${code}`)) })
    close = () => new Promise((done) => { child.once('exit', done); child.kill('SIGTERM'); setTimeout(done, 15000).unref() })
  } else {
    console.log(`open this address in the browser to compare in: ${address}`)
  }
  try {
    return { ...(await answered), sheet: pictures }
  } finally {
    clearTimeout(timer)
    await close()
    server.close()
    server.closeAllConnections()
  }
}

// ---- what it says -------------------------------------------------------------

const percent = (share) => (share < 0.0001 ? 'less than 0.01%' : `${(share * 100).toFixed(2)}%`)

/** The lines a person reads: capitals where the new build may not take the place of the other. */
function linesOf({ parts, card }) {
  const lines = [`drawn by ${card}`]
  for (const { name, stopped, moments, cost, newWords } of parts) {
    if (stopped) {
      lines.push(stopped.which === 'older' ? `${name}: the build in use stopped: ${stopped.words}`
        : `${name}: THE NEW BUILD STOPPED${name === 'from the start' ? '' : ' ON A STATE OF THE BUILD IN USE'}: ${stopped.words}`)
      continue
    }
    const loose = moments.filter((moment) => !moment.repeats)
    const other = moments.filter((moment) => moment.repeats && moment.share > 0)
    const same = moments.filter((moment) => moment.repeats && moment.share === 0)
    if (other.length) lines.push(`${name}: THE PICTURES DIFFER: ${other.map((moment) => `frame ${moment.frame}, ${percent(moment.share)} of the dots, by up to ${moment.most}`).join('; ')}`)
    if (same.length) lines.push(`${name}: pictures: the same at frames ${same.map((moment) => moment.frame).join(', ')}`)
    if (loose.length) lines.push(`${name}: the build in use does not repeat itself at frames ${loose.map((moment) => moment.frame).join(', ')}: look at the pictures`)
    const each = (which) => ['ee', 'gs', 'vu1'].map((thread) => cost[which][thread].toFixed(2)).join(' / ')
    lines.push(`${name}: a frame takes (console / picture / second vector unit) ${each('older')} ms before, ${each('newer')} ms now; ${cost.older.percent.toFixed(0)}% and ${cost.newer.percent.toFixed(0)}% of the console's speed with no limit`)
    if (newWords.length) lines.push(`${name}: THE NEW BUILD SAYS what the other did not: ${newWords.join(' | ')}`)
  }
  return lines
}

const result = await inPage()
const lines = linesOf(result)
for (const line of lines) console.log(line)
if (option('out')) {
  const out = resolve(option('out'))
  mkdirSync(out, { recursive: true })
  const { sheet, ...rest } = result
  if (sheet) writeFileSync(join(out, 'pictures.png'), sheet)
  writeFileSync(join(out, 'result.json'), `${JSON.stringify({ ...rest, builds: reports.map((report) => report.build_id), lines }, null, 2)}\n`)
  console.log(`pictures: ${join(out, 'pictures.png')}`)
}
process.exit(0)
