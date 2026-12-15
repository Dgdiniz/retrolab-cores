// Says which part of an FCEU state differs when a match played the rollback
// way stops agreeing with the same match played straight.
//
// The determinism test of the libretrolab repository says that two states
// differ; this names the chunks (FCEU's state is a list of named chunks),
// which is what points at the variable a state leaves out.
//
// usage: RL_HOST_WEB=<folder of hosted-core.mjs> node where_states_differ.mjs <module.mjs> <game> <seed> [--variant NAME]
//
// Variants, from the least to the most a rollback does:
//   save-each-frame        a state taken before every frame
//   save-load-each-frame   taken and loaded straight back
//   headless               every frame run without picture or sound
//   rollback-presented     a wrong guess, the state loaded back, the frame run again
//   rollback               the same, the frame run again without picture or sound
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { basename, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
const hostWeb = resolve(process.env.RL_HOST_WEB ?? '../libretrolab/host/web')
const { HostedCore } = await import(pathToFileURL(resolve(hostWeb, 'hosted-core.mjs')).href)

const [modulePath, gamePath, seedText, ...flags] = process.argv.slice(2)
const variant = flags[flags.indexOf('--variant') + 1] ?? 'rollback'
const game = readFileSync(resolve(gamePath))
const { default: createModule } = await import(pathToFileURL(resolve(modulePath)).href)
const digest = (b) => createHash('sha256').update(b).digest('hex')
function generator(seed) { let x = (seed * 2654435761) >>> 0 || 1; return () => { x ^= x << 13; x >>>= 0; x ^= x >>> 17; x ^= x << 5; x >>>= 0; return x / 4294967296 } }
const HELD = [1 << 4, 1 << 5, 1 << 6, 1 << 7, 1 << 0, 1 << 8, 1 << 1, 1 << 9, 1 << 3]
function inputsOf(next, frames) { const out = new Uint16Array(frames); let held = 0, until = 0; for (let f = 0; f < frames; f++) { if (f >= until) { held = 0; const c = Math.floor(next() * 3); for (let i = 0; i < c; i++) held |= HELD[Math.floor(next() * HELD.length)]; until = f + 1 + Math.floor(next() * 24) } out[f] = held } return out }
const boot = async () => { const c = await HostedCore.create(createModule, { game: new Uint8Array(game), name: basename(gamePath), moduleOptions: { print() {}, printErr() {} } }); c.setShortLivedStates(true); return c }

/** FCEU's state: a 16-byte header, then sections of named chunks. */
function chunks(state) {
  const view = new DataView(state.buffer, state.byteOffset, state.byteLength)
  const out = []
  let at = 16
  while (at + 5 <= state.length) {
    const section = state[at]; const size = view.getUint32(at + 1, true); at += 5
    const end = at + size
    while (at + 8 <= end) {
      const name = String.fromCharCode(state[at], state[at + 1], state[at + 2], state[at + 3]).replace(/\0/g, '')
      const length = view.getUint32(at + 4, true)
      out.push({ section, name, from: at + 8, length })
      at += 8 + length
    }
    at = end
  }
  return out
}

const FRAMES = 1300
const next = generator(Number(seedText))
const late = inputsOf(next, FRAMES), other = inputsOf(next, FRAMES)
const run = (core, f, lateValue, headless) => { core.setInput(0, lateValue); core.setInput(1, other[f]); if (headless) core.runFrameHeadless(); else { core.runFrame(); core.takeAudio(1 << 20) } }

const a = await boot()
const b = await boot()
let found = false
for (let f = 0; f < FRAMES && !found; f++) {
  run(a, f, late[f], false)
  if (variant === 'save-each-frame') {
    // No wrong guesses and no loads: only a state taken before every frame.
    b.saveState(); run(b, f, late[f], false)
  } else if (variant === 'save-load-each-frame') {
    // A state taken and loaded straight back before every frame.
    const s = b.saveState(); b.loadState(s); run(b, f, late[f], false)
  } else if (variant === 'headless') {
    // Every frame run without picture or sound, no states at all.
    run(b, f, late[f], true)
  } else {
    // Every frame first with a wrong guess, then loaded back and run again.
    const s = b.saveState(); run(b, f, late[f] ^ (1 << 4), false); b.loadState(s); run(b, f, late[f], variant === 'rollback')
  }
  if ((f + 1) % 50 === 0) {
    const sa = a.saveState(), sb = b.saveState()
    if (digest(sa) !== digest(sb)) {
      found = true
      console.log(`${variant}: states differ after frame ${f + 1} (${sa.length} bytes)`)
      for (const chunk of chunks(sa)) {
        let differing = 0
        for (let i = 0; i < chunk.length; i++) if (sa[chunk.from + i] !== sb[chunk.from + i]) differing++
        if (differing) console.log(`  section ${chunk.section} chunk "${chunk.name}" (${chunk.length} bytes): ${differing} differ; straight ${Buffer.from(sa.subarray(chunk.from, chunk.from + Math.min(chunk.length, 8))).toString('hex')} against ${Buffer.from(sb.subarray(chunk.from, chunk.from + Math.min(chunk.length, 8))).toString('hex')}`)
      }
    }
  }
}
if (!found) console.log(`${variant}: the states agree at every check up to frame ${FRAMES}`)
