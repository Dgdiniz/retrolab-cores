// A state made by one build of a core, loaded into another build of it.
//
// usage: RL_HOST_WEB=<folder> node state_across_builds.mjs <older module.mjs> <newer module.mjs> <game>
//          [--system file]... [--frames N] [--after N]
//
// Players keep the states they saved: a build that replaces another has to
// open them. The older build plays --frames frames (900) and saves; the
// newer build, already running, loads that state; then both play --after
// frames (600) with the same buttons, and the tool counts the frames in which
// the two show the same picture. Two builds may give a colour slightly
// different values (another pixel format, another rounding of the palette),
// so a picture counts as the same when no pixel is more than 8 away in any
// colour; the frames that are the same byte for byte are counted too. The
// two builds are different programs, so the count need not be all of them; a
// state that does not load, or pictures that part at once, is what it is
// there to find.
import { readFileSync } from 'node:fs'
import { basename, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'

const args = process.argv.slice(2)
const VALUED = new Set(['--system', '--frames', '--after'])
const positional = args.filter((a, i) => !a.startsWith('--') && !VALUED.has(args[i - 1]))
const every = (name) => args.flatMap((a, i) => (a === `--${name}` ? [args[i + 1]] : []))
const [olderPath, newerPath, gamePath] = positional
const FRAMES = Number(every('frames')[0] ?? '900')
const AFTER = Number(every('after')[0] ?? '600')
const hostWeb = resolve(process.env.RL_HOST_WEB ?? '../libretrolab/host/web')
const { HostedCore } = await import(pathToFileURL(resolve(hostWeb, 'hosted-core.mjs')).href)
const game = readFileSync(resolve(gamePath))
const files = Object.fromEntries(every('system').map((p) => [basename(p), readFileSync(resolve(p))]))
const clock = { startMs: Date.UTC(2026, 0, 1, 12, 0, 0), utcOffsetSeconds: 0, held: true }
const boot = async (path) => {
  const { default: createModule } = await import(pathToFileURL(resolve(path)).href)
  return HostedCore.create(createModule, {
    game: new Uint8Array(game), name: basename(gamePath), files, clock, moduleOptions: { print() {}, printErr() {} },
  })
}
/** The largest difference in a colour between two pictures; Infinity when their sizes differ. */
function furthestApart(a, b) {
  if (a.length !== b.length) return Infinity
  let most = 0
  for (let i = 0; i < a.length; i++) {
    const d = a[i] > b[i] ? a[i] - b[i] : b[i] - a[i]
    if (d > most) most = d
  }
  return most
}
const CLOSE = 8
// Start is pressed now and then, so a game waiting at its title goes on.
const buttonsAt = (frame) => (frame % 90 < 8 ? 1 << 3 : 0)

const older = await boot(olderPath)
const newer = await boot(newerPath)
console.log(`from ${older.info.library} ${older.info.version} into ${newer.info.library} ${newer.info.version}`)
for (let f = 0; f < FRAMES; f++) {
  older.setInput(0, buttonsAt(f))
  older.runFrame()
  older.takeAudio(1 << 20)
}
const state = older.saveState()
// The newer build is somewhere else in the game when the state arrives.
for (let f = 0; f < 30; f++) {
  newer.runFrame()
  newer.takeAudio(1 << 20)
}
const loaded = newer.loadState(state)
console.log(`a state of ${state.length} bytes, taken at frame ${FRAMES}: ${loaded ? 'loads' : 'DOES NOT LOAD'}`)
if (!loaded) process.exit(1)
let same = 0
let exact = 0
let firstApart = -1
for (let f = 0; f < AFTER; f++) {
  older.setInput(0, buttonsAt(FRAMES + f))
  newer.setInput(0, buttonsAt(FRAMES + f))
  older.runFrame()
  newer.runFrame()
  older.takeAudio(1 << 20)
  newer.takeAudio(1 << 20)
  const apart = furthestApart(older.pictureBytes(), newer.pictureBytes())
  if (apart === 0) exact++
  if (apart <= CLOSE) same++
  else if (firstApart < 0) firstApart = f + 1
}
console.log(`the ${AFTER} frames after it: ${same} show the same picture in both builds (${exact} byte for byte)${firstApart < 0 ? '' : `, the first that does not is frame ${firstApart} after the load`}`)
