// One run of a game, the same in any JavaScript engine: the buttons come from
// a seeded generator, the clock is held, and at fixed frames the run notes a
// summary of the machine's state, of the picture and of the sound. It also
// takes a state now and then, runs on, loads it back and runs the same frames
// again without output, as a rollback does. Two engines that emulate alike
// give the same notes.
//
// It needs only what a page and Node both have.

function generator(seed) {
  let x = (seed * 2654435761) >>> 0 || 1
  return () => {
    x ^= x << 13; x >>>= 0
    x ^= x >>> 17
    x ^= x << 5; x >>>= 0
    return x / 4294967296
  }
}

const HELD = [1 << 4, 1 << 5, 1 << 6, 1 << 7, 1 << 0, 1 << 8, 1 << 1, 1 << 9, 1 << 3]

function buttonsOf(next, frames) {
  const out = new Uint16Array(frames)
  let held = 0
  let until = 0
  for (let frame = 0; frame < frames; frame++) {
    if (frame >= until) {
      held = 0
      const count = Math.floor(next() * 3)
      for (let i = 0; i < count; i++) held |= HELD[Math.floor(next() * HELD.length)]
      until = frame + 1 + Math.floor(next() * 24)
    }
    out[frame] = held
  }
  return out
}

/** FNV-1a, 32 bits, over bytes. */
function fnv(bytes, seed = 0x811c9dc5) {
  let hash = seed
  for (let i = 0; i < bytes.length; i++) {
    hash ^= bytes[i]
    hash = Math.imul(hash, 0x01000193)
  }
  return hash >>> 0
}

export const SESSION_CLOCK = { startMs: Date.UTC(2026, 0, 1, 12, 0, 0), utcOffsetSeconds: 0, held: true }

/**
 * @returns {{ notes: string[], frameMs: number, info: object }}
 */
export async function trace({ HostedCore, createModule, game, name, files = {}, frames = 3000, every = 100, seed = 1 }) {
  const core = await HostedCore.create(createModule, {
    game, name, files, clock: SESSION_CLOCK, moduleOptions: { print() {}, printErr() {} },
  })
  core.setShortLivedStates(true)
  const next = generator(seed)
  const one = buttonsOf(next, frames)
  const two = buttonsOf(next, frames)
  const notes = []
  let sound = 0x811c9dc5
  let spent = 0
  // The whole run by the wall clock too: a browser may round the fine timer.
  const began = Date.now()
  const run = (frame, headless) => {
    core.setInput(0, one[frame])
    core.setInput(1, two[frame])
    if (headless) { core.runFrameHeadless(); return }
    const started = performance.now()
    core.runFrame()
    spent += performance.now() - started
    const samples = core.takeAudio(1 << 20)
    sound = fnv(new Uint8Array(samples.buffer, samples.byteOffset, samples.byteLength), sound)
  }
  for (let frame = 0; frame < frames; frame++) {
    // Now and then: seven frames ahead, back to where it was, and the same
    // seven again without output.
    if (frame % 250 === 120 && frame + 7 < frames) {
      const kept = core.saveState()
      for (let i = 0; i < 7; i++) run(frame + i, true)
      core.loadState(kept)
    }
    run(frame, false)
    if ((frame + 1) % every === 0) {
      const picture = core.pictureBytes()
      notes.push(`${frame + 1} state ${core.stateHash().toString(16)} picture ${fnv(picture).toString(16)} sound ${sound.toString(16)}`)
    }
  }
  const info = core.info
  core.unload()
  return { notes, frameMs: spent / frames, wholeMs: Date.now() - began, info: `${info.library} ${info.version}` }
}
