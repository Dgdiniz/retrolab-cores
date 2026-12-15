// Does a loaded state bring the game's save memory back?
//
// usage: RL_HOST_WEB=<folder> node save_memory_probe.mjs <module.mjs> <game> [--system file]... [--frames N]
//
// A state is taken, one byte of the save memory is changed, and the state is
// loaded back. For a rollback the byte has to come back: what a frame wrote
// to the save memory would otherwise outlive the frame, and the two sides of
// a match would hold different saves. For a state the player keeps, a core
// may leave the save memory as it is, so that loading an old state does not
// undo a save made since. The probe asks both ways and says what the core
// does in each.
import { readFileSync } from 'node:fs'
import { basename, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'

const args = process.argv.slice(2)
const VALUED = new Set(['--system', '--frames'])
const positional = args.filter((a, i) => !a.startsWith('--') && !VALUED.has(args[i - 1]))
const every = (name) => args.flatMap((a, i) => (a === `--${name}` ? [args[i + 1]] : []))
const [modulePath, gamePath] = positional
const FRAMES = Number(every('frames')[0] ?? '120')
const hostWeb = resolve(process.env.RL_HOST_WEB ?? '../libretrolab/host/web')
const { HostedCore } = await import(pathToFileURL(resolve(hostWeb, 'hosted-core.mjs')).href)
const { default: createModule } = await import(pathToFileURL(resolve(modulePath)).href)
const game = readFileSync(resolve(gamePath))
const files = Object.fromEntries(every('system').map((p) => [basename(p), readFileSync(resolve(p))]))
const clock = { startMs: Date.UTC(2026, 0, 1, 12, 0, 0), utcOffsetSeconds: 0, held: true }

for (const shortLived of [true, false]) {
  const core = await HostedCore.create(createModule, {
    game: new Uint8Array(game), name: basename(gamePath), files, clock, moduleOptions: { print() {}, printErr() {} },
  })
  core.setShortLivedStates(shortLived)
  for (let f = 0; f < FRAMES; f++) { core.runFrame(); core.takeAudio(1 << 20) }
  const memory = core.memory(0)
  if (!memory) {
    console.log('the core exposes no save memory for this game')
    break
  }
  const state = core.saveState()
  // The middle of the memory: its first bytes are, in some cores, a header
  // the core rewrites.
  const at = memory.length >> 1
  const before = memory[at]
  memory[at] = before ^ 0x5a
  core.loadState(state)
  const after = core.memory(0)[at]
  console.log(`${shortLived ? 'short-lived states' : 'kept states       '}: save memory of ${memory.length} bytes; a byte changed after the state was taken ${after === before ? 'comes back with the state' : 'stays as changed'}`)
}
