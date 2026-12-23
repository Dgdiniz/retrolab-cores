#!/usr/bin/env node
// Compares a build in use with the one that would take its place, with one
// game: side_by_side.mjs says what is compared and how.
//
// usage: node compare_builds.mjs <folder of the build in use> <folder of the new one> <game>
//          [--name <the game's file name>] [--system <file>]... [--beside <file>]...
//          [--option key=value]... [--frames N] [--after N] [--seed N]
//          [--opening <button>,<button>...]
//          [--out <dir>] [--host <libretrolab dir>]
//          [--browser "<command>"] [--playwright <a package.json>] [--limit <seconds>]
//
// The folders are the ones tools/build/build_core.py writes. --system places
// a file in the core's system folder (a BIOS; name=path gives it another
// name there, folders included); --beside places one beside the game (the
// tracks of a cue sheet).
//
// --opening names the buttons pressed by turns in the first seconds, when
// Start and A do not leave a game's titles: select,start,a puts a coin in an
// arcade machine.
//
// A core that draws by the processor runs here. One that draws with the
// graphics card runs in a page this command serves: in the browser --browser
// opens (a command, given the address last; it is ended when the page has
// answered), in Playwright's Chromium when --playwright says where that
// package is (it draws with no graphics card: right, and slow), or in
// whichever browser opens the address it prints.
//
// --limit is how long the comparison may go without saying how far it is
// (180 s): after that it is ended. A build that opened a state of the other
// one and never came back is reported as that, with all that was known.
//
// With --out it writes result.json and pictures.png: the pictures of both
// builds at the same frames, the one in use on the left.
//
// SPDX-License-Identifier: MIT
import { spawn } from 'node:child_process'
import { createReadStream, existsSync, mkdirSync, readFileSync, statSync, writeFileSync } from 'node:fs'
import http from 'node:http'
import { createRequire } from 'node:module'
import { basename, dirname, extname, join, normalize, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { Worker, isMainThread, parentPort } from 'node:worker_threads'
import { deflateSync } from 'node:zlib'
import { linesOf, sideBySide } from './side_by_side.mjs'

const HERE = dirname(fileURLToPath(import.meta.url))
const args = process.argv.slice(2)
const every = (name) => args.flatMap((a, i) => (a === `--${name}` ? [args[i + 1]] : []))
const option = (name, fallback) => every(name).at(-1) ?? fallback
const positional = args.filter((a, i) => !a.startsWith('--') && !(args[i - 1] ?? '').startsWith('--'))
if (positional.length !== 3) {
  console.error('usage: node compare_builds.mjs <folder of the build in use> <folder of the new one> <game> [--name N] [--system F]... [--beside F]... [--option K=V]... [--frames N] [--after N] [--seed N] [--opening B,B] [--out DIR] [--host DIR] [--browser CMD] [--playwright PACKAGE_JSON] [--limit S]')
  process.exit(2)
}
const [olderDir, newerDir, gamePath] = positional.map((path) => resolve(path))
const host = resolve(option('host', join(HERE, '..', '..', '..', 'libretrolab')))
const reports = [olderDir, newerDir].map((folder) => JSON.parse(readFileSync(join(folder, 'report.json'), 'utf8')))
/** `name=path`, or a path alone, which goes by its own file name. */
// A word that is a file as it stands is a path, whatever it is called; any other is name=path.
const placed = (list) => list.map((word) => {
  const at = existsSync(word) ? -1 : word.indexOf('=')
  return at > 0 ? [word.slice(0, at), resolve(word.slice(at + 1))] : [basename(word), resolve(word)]
})
const system = placed(every('system'))
const beside = placed(every('beside'))
const name = option('name', basename(gamePath))
const settings = {
  options: every('option').map((pair) => [pair.slice(0, pair.indexOf('=')), pair.slice(pair.indexOf('=') + 1)]),
  frames: Number(option('frames', '3600')),
  after: Number(option('after', '600')),
  seed: Number(option('seed', '1')),
  opening: option('opening')?.split(','),
  drawFramesRunAgain: !!reports[1].draw_frames_run_again,
}

/**
 * The answer of a comparison that runs somewhere else, a thread or a page:
 * its result, or, when it says nothing for the limit, what it had said
 * before it opened the state it never came back from.
 */
function awaited() {
  const started = performance.now()
  const limit = Number(option('limit', '180'))
  let settle
  let known = null
  let timer
  const answered = new Promise((done, failed) => { settle = { done, failed } })
  const silent = () => (known ? settle.done(known) : settle.failed(new Error(`the comparison said nothing for ${limit} s`)))
  const heard = () => { clearTimeout(timer); timer = setTimeout(silent, limit * 1000) }
  heard()
  return {
    answered: answered.finally(() => clearTimeout(timer)),
    /** How far it is, for whoever waits: apart from the lines of the result. */
    tell: (words) => { heard(); console.error(`  [${((performance.now() - started) / 1000).toFixed(0)} s] ${words}`) },
    soFar: (result) => { heard(); known = result },
    done: (result) => settle.done(result),
    failed: (error) => settle.failed(error),
  }
}

// ---- in Node ----------------------------------------------------------------

/** The comparison itself, in a thread of its own: a core that never returns is ended with it. */
async function inThread() {
  const { HostedCore } = await import(pathToFileURL(join(host, 'host', 'web', 'hosted-core.mjs')).href)
  const [older, newer] = await Promise.all([olderDir, newerDir].map(async (folder, i) =>
    (await import(pathToFileURL(join(folder, reports[i].module.file)).href)).default))
  const game = readFileSync(gamePath)
  const bytesOf = (list) => Object.fromEntries(list.map(([file, path]) => [file, new Uint8Array(readFileSync(path))]))
  const contentOf = () => ({ game: new Uint8Array(game), name, files: bytesOf(system), siblings: bytesOf(beside) })
  const say = (kind) => (what) => parentPort.postMessage({ kind, what })
  say('done')(await sideBySide({ HostedCore, older, newer, contentOf, tell: say('tell'), soFar: say('soFar'), ...settings }))
}

async function here() {
  const answer = awaited()
  const thread = new Worker(new URL(import.meta.url), { argv: args })
  thread.on('message', ({ kind, what }) => answer[kind](what))
  thread.on('error', answer.failed)
  thread.on('exit', () => answer.failed(new Error('the comparison ended without an answer')))
  try {
    return await answer.answered
  } finally {
    void thread.terminate()
  }
}

// ---- in a page --------------------------------------------------------------

const PAGE = `<!doctype html><meta charset="utf-8"><title>Two builds side by side</title><p>Comparing two builds.</p>
<script type="module">
import { HostedCore } from '/host/hosted-core.mjs'
import { sideBySide } from '/tool/side_by_side.mjs'
const bytes = async (address) => {
  const answer = await fetch(address)
  if (!answer.ok) throw new Error(address + ' answered ' + answer.status)
  return new Uint8Array(await answer.arrayBuffer())
}
const send = (path, body) => fetch(path, { method: 'POST', body })
const words = (result) => JSON.stringify(result, (key, value) => (key === 'rgba' ? undefined : value))
const probe = document.createElement('canvas').getContext('webgl2')
const names = probe?.getExtension('WEBGL_debug_renderer_info')
const where = { card: probe ? probe.getParameter(names ? names.UNMASKED_RENDERER_WEBGL : probe.RENDERER) : 'none', browser: navigator.userAgent }
let sent = false
// The pictures go once, before the state is opened: nothing after it adds one.
const sendPictures = async (result) => {
  if (sent) return
  sent = true
  for (const [i, moment] of result.moments.entries()) {
    for (const which of ['older', 'newer']) await send('/picture/' + i + '/' + which, moment[which].rgba)
  }
}
try {
  const input = await (await fetch('/input.json')).json()
  const all = async (list, kind) => Object.fromEntries(await Promise.all(list.map(async (file, i) => [file, await bytes('/' + kind + '/' + i)])))
  const [game, files, siblings] = await Promise.all([bytes('/game'), all(input.system, 'system'), all(input.beside, 'beside')])
  const copyOf = (set) => Object.fromEntries(Object.entries(set).map(([file, data]) => [file, data.slice()]))
  const factoryOf = async (which) => {
    const { default: create } = await import('/' + which + '/' + input.modules[which])
    return (options) => create({ ...options, locateFile: (file) => '/' + which + '/' + file })
  }
  const result = await sideBySide({
    HostedCore, older: await factoryOf('older'), newer: await factoryOf('newer'),
    contentOf: () => ({ game: game.slice(), name: input.name, files: copyOf(files), siblings: copyOf(siblings) }),
    canvas: () => document.createElement('canvas'), tell: (words) => void send('/told', words),
    soFar: async (known) => { await sendPictures(known); await send('/so-far', words({ ...known, ...where })) },
    ...input.settings,
  })
  await sendPictures(result)
  await send('/result', words({ ...result, ...where }))
} catch (error) {
  await send('/failed', String(error?.stack ?? error))
}
document.querySelector('p').textContent = 'Done: this page can be closed.'
</script>`

const TYPES = { '.mjs': 'text/javascript', '.js': 'text/javascript', '.wasm': 'application/wasm' }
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

async function inPage() {
  const folders = { host: join(host, 'host', 'web'), tool: HERE, older: olderDir, newer: newerDir }
  const pictures = new Map()
  const answer = awaited()
  const fileOf = (path) => {
    if (path === '/game') return gamePath
    const [, folder, ...rest] = path.split('/')
    if (folder === 'system' || folder === 'beside') return { system, beside }[folder][Number(rest[0])]?.[1]
    const inside = normalize(rest.join('/'))
    return folders[folder] && !inside.startsWith('..') ? join(folders[folder], inside) : null
  }
  const server = http.createServer(async (request, response) => {
    const path = decodeURIComponent(new URL(request.url, 'http://here').pathname)
    try {
      if (request.method === 'POST') {
        const body = await bodyOf(request)
        response.writeHead(204, HEADERS).end()
        if (path === '/result') answer.done(JSON.parse(body.toString('utf8')))
        else if (path === '/failed') answer.failed(new Error(body.toString('utf8')))
        else if (path === '/told') answer.tell(body.toString('utf8'))
        else if (path === '/so-far') answer.soFar(JSON.parse(body.toString('utf8')))
        else if (path.startsWith('/picture/')) pictures.set(path.slice(9), new Uint8Array(body))
        return
      }
      if (path === '/') return response.writeHead(200, { ...HEADERS, 'content-type': 'text/html; charset=utf-8' }).end(PAGE)
      if (path === '/input.json') {
        return response.writeHead(200, { ...HEADERS, 'content-type': 'application/json' }).end(JSON.stringify({
          name, settings, system: system.map(([file]) => file), beside: beside.map(([file]) => file),
          modules: { older: reports[0].module.file, newer: reports[1].module.file },
        }))
      }
      const file = fileOf(path)
      if (!file || !statSync(file).isFile()) throw new Error('no such file')
      response.writeHead(200, { ...HEADERS, 'content-type': TYPES[extname(file)] ?? 'application/octet-stream', 'content-length': statSync(file).size })
      createReadStream(file).pipe(response)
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
    child.on('exit', (code) => { if (code) answer.failed(new Error(`the browser's command ended with ${code}`)) })
    close = () => new Promise((done) => { child.once('exit', done); child.kill('SIGTERM'); setTimeout(done, 15000).unref() })
  } else if (option('playwright')) {
    const { chromium } = createRequire(resolve(option('playwright')))('playwright')
    const browser = await chromium.launch({ headless: true, args: ['--enable-unsafe-swiftshader', '--use-gl=angle', '--use-angle=swiftshader', '--mute-audio'] })
    await (await browser.newPage()).goto(address)
    close = () => browser.close()
  } else {
    console.log(`open this address in the browser to compare in: ${address}`)
  }
  try {
    const result = await answer.answered
    result.moments.forEach((moment, i) => {
      for (const which of ['older', 'newer']) moment[which].rgba = pictures.get(`${i}/${which}`)
    })
    return result
  } finally {
    await close()
    server.close()
    server.closeAllConnections()
  }
}

// ---- pictures ---------------------------------------------------------------

const CRC = Uint32Array.from({ length: 256 }, (_, n) => {
  let c = n
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1
  return c >>> 0
})
function pngOf(width, height, rgba) {
  const chunk = (type, data) => {
    const head = Buffer.alloc(8)
    head.writeUInt32BE(data.length, 0)
    head.write(type, 4, 'latin1')
    let crc = 0xffffffff
    for (const part of [head.subarray(4), data]) for (const byte of part) crc = CRC[(crc ^ byte) & 255] ^ (crc >>> 8)
    const tail = Buffer.alloc(4)
    tail.writeUInt32BE((crc ^ 0xffffffff) >>> 0)
    return Buffer.concat([head, data, tail])
  }
  const size = Buffer.alloc(13)
  size.writeUInt32BE(width, 0)
  size.writeUInt32BE(height, 4)
  size.set([8, 6, 0, 0, 0], 8)
  const rows = Buffer.alloc(height * (width * 4 + 1))
  for (let y = 0; y < height; y++) rows.set(rgba.subarray(y * width * 4, (y + 1) * width * 4), y * (width * 4 + 1) + 1)
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', size), chunk('IDAT', deflateSync(rows)), chunk('IEND', Buffer.alloc(0))])
}

/** One picture of all the moments kept: a row each, the build in use on the left. */
function sheetOf(moments) {
  const GAP = 8
  const left = Math.max(...moments.map((moment) => moment.older.width))
  const width = left + GAP + Math.max(...moments.map((moment) => moment.newer.width))
  const heights = moments.map((moment) => Math.max(moment.older.height, moment.newer.height))
  const height = heights.reduce((sum, h) => sum + h + GAP, -GAP)
  const sheet = new Uint8Array(width * height * 4)
  for (let i = 0; i < sheet.length; i += 4) sheet.set([48, 48, 48, 255], i)
  let top = 0
  moments.forEach((moment, i) => {
    for (const [side, at] of [[moment.older, 0], [moment.newer, left + GAP]]) {
      for (let y = 0; y < side.height; y++) {
        const row = side.rgba.slice(y * side.width * 4, (y + 1) * side.width * 4)
        // A core may leave the fourth byte at any value: the picture is opaque.
        for (let x = 3; x < row.length; x += 4) row[x] = 255
        sheet.set(row, ((top + y) * width + at) * 4)
      }
    }
    top += heights[i] + GAP
  })
  return pngOf(width, height, sheet)
}

if (!isMainThread) {
  await inThread()
} else {
  const result = reports.some((report) => report.gpu) ? await inPage() : await here()
  result.builds = reports.map((report) => report.build_id)
  for (const line of linesOf(result)) console.log(line)
  if (option('out')) {
    const out = resolve(option('out'))
    mkdirSync(out, { recursive: true })
    if (result.moments.length) writeFileSync(join(out, 'pictures.png'), sheetOf(result.moments))
    const said = result.moments.map(({ frame }) => frame)
    writeFileSync(join(out, 'result.json'), `${JSON.stringify({ ...result, moments: said, lines: linesOf(result) }, null, 2)}\n`)
    console.log(`pictures at frames ${said.join(', ')}: ${join(out, 'pictures.png')}`)
  }
  // A core with threads of its own keeps Node waiting for them.
  process.exit(0)
}
