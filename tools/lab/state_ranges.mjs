// Plays a match straight and the rollback way (a wrong guess every frame, the
// state loaded back, the frame run again) and prints the ranges of state
// bytes that differ at the first check where they do.
//
// usage: RL_HOST_WEB=<folder> node state_ranges.mjs <module.mjs> <game> <seed> [--system file]... [--frames N] [--late-port P] [--every N] [--variant NAME] [--sender-keeps] [--draw-again] [--ignore FROM..TO]...
//
// Variants: wrong (the default: a frame with a wrong guess, the state loaded
// back, the frame run again), same (the frame run with the right buttons,
// the state loaded back, the frame run again), load-only (the state taken
// and loaded straight back before the frame).
//
// --ignore leaves a range of state bytes out of the comparison, to look past a
// difference already understood at the next one.
import { readFileSync } from 'node:fs'
import { basename, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
const args = process.argv.slice(2)
const VALUED = new Set(['--system', '--frames', '--late-port', '--every', '--variant', '--dump', '--ignore'])
const positional = args.filter((a, i) => !a.startsWith('--') && !VALUED.has(args[i - 1]))
const every = (name) => args.flatMap((a, i) => (a === `--${name}` ? [args[i + 1]] : []))
const [modulePath, gamePath, seedText] = positional
const FRAMES = Number(every('frames')[0] ?? '1300')
const LATE = Number(every('late-port')[0] ?? '1')
const CHECK = Number(every('every')[0] ?? '50')
const VARIANT = every('variant')[0] ?? 'wrong'
const IGNORED = every('ignore').map((pair) => pair.split('..').map(Number))
const ignored = (i) => IGNORED.some(([from, to]) => i >= from && i <= to)
const hostWeb = resolve(process.env.RL_HOST_WEB ?? '../libretrolab/host/web')
const { HostedCore } = await import(pathToFileURL(resolve(hostWeb, 'hosted-core.mjs')).href)
const game = readFileSync(resolve(gamePath))
const files = Object.fromEntries(every('system').map((p) => [basename(p), readFileSync(resolve(p))]))
const { default: createModule } = await import(pathToFileURL(resolve(modulePath)).href)
function generator(seed) { let x = (seed * 2654435761) >>> 0 || 1; return () => { x ^= x << 13; x >>>= 0; x ^= x >>> 17; x ^= x << 5; x >>>= 0; return x / 4294967296 } }
const HELD = [1 << 4, 1 << 5, 1 << 6, 1 << 7, 1 << 0, 1 << 8, 1 << 1, 1 << 9, 1 << 3]
function inputsOf(next, frames) { const out = new Uint16Array(frames); let held = 0, until = 0; for (let f = 0; f < frames; f++) { if (f >= until) { held = 0; const c = Math.floor(next() * 3); for (let i = 0; i < c; i++) held |= HELD[Math.floor(next() * HELD.length)]; until = f + 1 + Math.floor(next() * 24) } out[f] = held } return out }
const bootAlone = async () => { const c = await HostedCore.create(createModule, { game: new Uint8Array(game), name: basename(gamePath), files, moduleOptions: { print() {}, printErr() {} } }); c.setShortLivedStates(true); return c }
const next = generator(Number(seedText))
const late = inputsOf(next, FRAMES), prompt = inputsOf(next, FRAMES)
const a = await bootAlone(), b = await bootAlone()
// The straight instance loads its own first state too unless --sender-keeps:
// a core may drop, on a load, something it holds right after it starts, and
// the two sides of a session then differ from the first frame.
const first = a.saveState()
if (!args.includes('--sender-keeps')) a.loadState(first)
b.loadState(first)
// --draw-again: frames run again are drawn too (still told they are a replay),
// for a core in which skipping the picture changes the machine.
const DRAW_AGAIN = args.includes('--draw-again')
const run = (core, f, lateValue, headless) => {
  core.setInput(LATE, lateValue)
  core.setInput(1 - LATE, prompt[f])
  if (headless && !DRAW_AGAIN) core.runFrameHeadless()
  else if (headless) { core.runFrameAs({ present: true, phase: 'replay' }); core.takeAudio(1 << 20) }
  else { core.runFrame(); core.takeAudio(1 << 20) }
}
for (let f = 0; f < FRAMES; f++) {
  run(a, f, late[f], false)
  const s = b.saveState()
  if (VARIANT === 'wrong') run(b, f, late[f] ^ (1 << 4) ^ (1 << 0), false)
  if (VARIANT === 'same') run(b, f, late[f], false)
  b.loadState(s)
  run(b, f, late[f], true)
  if ((f + 1) % CHECK === 0) {
    const sa = a.saveState(), sb = b.saveState()
    const ranges = []
    let from = -1
    for (let i = 0; i <= sa.length; i++) {
      const differs = i < sa.length && sa[i] !== sb[i] && !ignored(i)
      if (differs && from < 0) from = i
      if (!differs && from >= 0) { ranges.push([from, i - 1]); from = -1 }
    }
    if (ranges.length) {
      // Ranges that sit close together are one place.
      const merged = []
      for (const r of ranges) { const lastRange = merged[merged.length - 1]; if (lastRange && r[0] - lastRange[1] < 64) lastRange[1] = r[1]; else merged.push([...r]) }
      console.log(`${VARIANT}: states differ after frame ${f + 1} (${sa.length} bytes): ${ranges.length} runs of bytes, in ${merged.length} places`)
      for (const [x, y] of merged.slice(0, 12)) console.log(`  ${x}..${y} (${y - x + 1} bytes): straight ${Buffer.from(sa.subarray(x, Math.min(y + 1, x + 12))).toString('hex')} against ${Buffer.from(sb.subarray(x, Math.min(y + 1, x + 12))).toString('hex')}`)
      for (const pair of every('dump')) {
        const [from, length] = pair.split(':').map(Number)
        const words = (bytes) => { const out = []; for (let i = 0; i < length; i += 4) out.push(Buffer.from(bytes.subarray(from + i, from + i + 4)).toString('hex')); return out.join(' ') }
        console.log(`  from ${from}, straight: ${words(sa)}`)
        console.log(`  from ${from}, rollback: ${words(sb)}`)
      }
      process.exit(0)
    }
  }
}
console.log(`${VARIANT}: the states agree at every check up to frame ${FRAMES}`)
