// Two builds of one core, side by side: the same game, the same buttons, the
// same clock. It says in what they differ, so that a person can decide
// whether the newer one takes the place of the one in use.
//
// It runs wherever a core runs: Node, for a core that draws by the
// processor, and a page, for one that draws with the graphics card
// (compare_builds.mjs drives both).
//
// Two builds are two programs. When the original made the console more exact,
// the same buttons may lead to another moment of the game, and the pictures
// part without anything being wrong: the counts say that it happened, and the
// pictures kept from along the way are for a person to look at.

/** The system folder the host's wrapper gives a core. */
const SYSTEM_DIR = '/rl/system'

const RETROPAD = { b: 0, y: 1, select: 2, start: 3, up: 4, down: 5, left: 6, right: 7, a: 8, x: 9, l: 10, r: 11 }
const ACTIONS = ['b', 'a', 'y', 'x', 'l', 'r']
const WAYS = [['up'], ['down'], ['left'], ['right'], ['right'], ['up', 'left'], ['up', 'right'], ['down', 'right']]

/** How the host writes a line the core logs as an error. */
const COMPLAINT = '[core error]'

/** A picture counts as the same when no colour of a pixel is further apart than this. */
const CLOSE = 8

/** Frames each build runs before the other takes its turn, when the speed is measured, and how many turns. */
const TURN = 60
const TURNS = 20

function randomOf(seed) {
  let x = Math.imul(seed, 2654435761) >>> 0 || 1
  return () => {
    x ^= x << 13; x >>>= 0
    x ^= x >>> 17
    x ^= x << 5; x >>>= 0
    return x / 4294967296
  }
}

/**
 * What a person might press, frame by frame: Start and A by turns for the
 * first 15 seconds, to leave the titles and the first menus; then walking
 * somewhere, by the pad or the stick, while pressing buttons, and now and
 * then answering what may be a menu. The same seed presses the same.
 *
 * `opening` names other buttons for the first seconds: an arcade game waits
 * for its coin (select) before it takes Start.
 */
export function buttonsFor(seed, frames, opening = ['start', 'a']) {
  const random = randomOf(seed)
  const one = (list) => list[Math.floor(random() * list.length)]
  const bitsOf = (names) => names.reduce((bits, name) => bits | (1 << RETROPAD[name]), 0)
  const STILL = [0, 0]
  const list = []
  const hold = (buttons, stick, count) => {
    for (let i = 0; i < count && list.length < frames; i++) list.push({ buttons, stick })
  }
  const tap = (name, held = 0, stick = STILL) => {
    hold(held | bitsOf([name]), stick, 6)
    hold(held, stick, 6 + Math.floor(random() * 20))
  }
  for (let turn = 0; list.length < Math.min(900, frames); turn++) {
    hold(0, STILL, 40)
    tap(opening[turn % opening.length])
  }
  while (list.length < frames) {
    const kind = random()
    if (kind < 0.3) tap('a')
    else if (kind < 0.35) for (const name of opening) name !== 'a' && tap(name)
    else {
      const byStick = random() < 0.4
      const way = byStick ? 0 : bitsOf(one(WAYS))
      const stick = byStick ? [Math.round((random() * 2 - 1) * 32767), Math.round((random() * 2 - 1) * 32767)] : STILL
      for (let i = 1 + Math.floor(random() * 4); i > 0; i--) tap(one(ACTIONS), way, stick)
    }
  }
  return list
}

/** The largest difference in a colour between two pictures; Infinity when their sizes differ. */
export function furthestApart(a, b) {
  if (a.length !== b.length) return Infinity
  const words = a.length >> 2
  if (a.byteOffset % 4 === 0 && b.byteOffset % 4 === 0) {
    const p = new Uint32Array(a.buffer, a.byteOffset, words)
    const q = new Uint32Array(b.buffer, b.byteOffset, words)
    let i = 0
    while (i < words && p[i] === q[i]) i++
    if (i === words) return 0
  }
  let most = 0
  for (let i = 0; i < a.length; i++) {
    const d = a[i] > b[i] ? a[i] - b[i] : b[i] - a[i]
    if (d > most) most = d
  }
  return most
}

/** Whether a picture is one colour all over, as a screen between two scenes is: it shows nothing to compare. */
export function isBlank(rgba) {
  for (let i = 4; i < rgba.length; i++) if (i % 4 !== 3 && rgba[i] !== rgba[i % 4]) return false
  return true
}

/**
 * Whether nothing new has been shown for a while: told each picture in turn,
 * it says when the last seconds held a still screen, or the same pictures
 * coming back, as a paused game shows with a word moving on it. A game that
 * draws each picture for two or three frames is not one: its pictures repeat,
 * and none comes back. Measured in a game whose paused screen moves for four
 * seconds before it repeats: of the pictures it showed in three seconds, 55 to
 * 74% were new, and 92 to 100% while it was played.
 */
export function stillness(frames = 180) {
  let seen = []
  return (rgba) => {
    const words = rgba.byteOffset % 4 ? rgba : new Uint32Array(rgba.buffer, rgba.byteOffset, rgba.length >> 2)
    let sum = rgba.length
    // One in five tells a picture from the next, and a large one is read each frame.
    for (let i = 0; i < words.length; i += 5) sum = Math.imul(sum ^ words[i], 16777619)
    seen.push(sum)
    if (seen.length > frames) seen.shift()
    if (seen.length < frames) return false
    const shown = seen.filter((one, i) => one !== seen[i - 1]).length
    if (new Set(seen).size > Math.max(2, shown * 0.8)) return false
    seen = []
    return true
  }
}

function sameBytes(a, b) {
  if (a.length !== b.length) return false
  for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false
  return true
}

function differingBytes(a, b) {
  let count = Math.abs(a.length - b.length)
  for (let i = Math.min(a.length, b.length) - 1; i >= 0; i--) if (a[i] !== b[i]) count++
  return count
}

/** What two lists of options have apart: options that came and went, and those whose words changed. */
export function optionsApart(older, newer) {
  const before = new Map(older.map((option) => [option.key, option]))
  const after = new Map(newer.map((option) => [option.key, option]))
  const valuesOf = (option) => (option.spec ?? '').split('; ').slice(1).join('; ').split('|').filter(Boolean)
  const changed = []
  for (const [key, option] of after) {
    const was = before.get(key)
    if (!was || was.spec === option.spec) continue
    const [had, has] = [valuesOf(was), valuesOf(option)]
    changed.push({
      key,
      default: had[0] === has[0] ? null : [had[0] ?? '', has[0] ?? ''],
      gone: had.filter((value) => !has.includes(value)),
      new: has.filter((value) => !had.includes(value)),
    })
  }
  return {
    added: [...after.values()].filter((option) => !before.has(option.key)).map((option) => `${option.key} = ${valuesOf(option)[0] ?? ''}`),
    removed: [...before.keys()].filter((key) => !after.has(key)),
    changed: changed.filter((entry) => entry.default || entry.gone.length || entry.new.length),
  }
}

const median = (list) => {
  const sorted = [...list].sort((a, b) => a - b)
  return sorted.length ? sorted[Math.floor(sorted.length / 2)] : 0
}

/** Lets the page breathe between runs of frames; nothing to do in Node. */
const breathe = () => (typeof document === 'undefined' ? null : new Promise((done) => setTimeout(done, 0)))

/**
 * @param {object} input
 * @param {typeof import('../../../libretrolab/host/web/hosted-core.mjs').HostedCore} input.HostedCore
 * @param {Function} input.older the factory of the module in use
 * @param {Function} input.newer the factory of the module that would take its place
 * @param {() => { game: Uint8Array, name: string, files: object, siblings: object }} input.contentOf
 *   the game and what goes with it, a fresh copy each time: a core keeps what it is given
 * @param {Array<[string, string]>} input.options options set before each starts
 * @param {number} input.frames how many frames are compared
 * @param {number} input.after how many frames are compared after the older's state is loaded in the newer
 * @param {number} input.seed which buttons are pressed
 * @param {string[]} input.opening the buttons pressed by turns in the first seconds
 * @param {number} input.keep how many pictures along the way are kept: at even distances, each put off
 *   while the screen of the build in use is one colour
 * @param {(() => object) | null} input.canvas makes a canvas for a core that draws with the graphics card
 * @param {(words: string) => void} input.tell told how far it is, now and then
 * @param {(result: object) => unknown} input.soFar given what is known before the older's state is opened
 *   in the newer, worded as if the newer never came back from it: a core that reads another's state
 *   wrong may run on for ever, and nothing after that is heard
 */
export async function sideBySide({ HostedCore, older, newer, contentOf, options = [], frames = 3600, after = 600, seed = 1, opening = undefined, keep = 4, canvas = null, drawFramesRunAgain = false, tell = () => {}, soFar = () => {} }) {
  const clock = { startMs: Date.UTC(2026, 0, 1, 12, 0, 0), utcOffsetSeconds: 0, held: true }
  const said = { older: [], newer: [] }
  const boot = async (which, createModule) => {
    const { game, name, files, siblings } = contentOf()
    const words = (line) => { if (said[which].length < 200) said[which].push(String(line)) }
    // A core may look for a file in a folder of its own inside the system one.
    const withFolders = async (moduleOptions) => {
      const module = await createModule(moduleOptions)
      for (const file of Object.keys(files)) {
        if (file.includes('/')) module.FS.mkdirTree(`${SYSTEM_DIR}/${file.slice(0, file.lastIndexOf('/'))}`)
      }
      return module
    }
    try {
      return await HostedCore.create(withFolders, {
        game, name, files, siblings, options, clock, drawFramesRunAgain,
        gpuCanvas: canvas ? canvas() : null, moduleOptions: { print: words, printErr: words },
      })
    } catch (error) {
      throw new Error(`the ${which} build did not start the game: ${error?.message ?? error}`)
    }
  }
  const a = await boot('older', older)
  const b = await boot('newer', newer)
  tell('both builds started the game')
  const both = [a, b]
  const result = { seed, frames, versions: [a.info, b.info].map((info) => `${info.library} ${info.version}`) }

  // ---- what each says of itself -------------------------------------------
  const infoOf = (core) => ({ ...core.info, version: undefined, gpu: core.gpuActive })
  const [saysA, saysB] = both.map(infoOf)
  result.facts = Object.keys(saysB).filter((key) => saysA[key] !== saysB[key]).map((key) => ({ what: key, older: saysA[key], newer: saysB[key] }))
  result.options = optionsApart(a.options, b.options)
  // A build linked before the host listed a core's memory has no such list.
  const regionsOf = (core) => (core.module._rl_debug_region_count ? core.memoryRegions : [])
    .map((region) => ({ name: region.name, start: region.start, length: region.length }))
  const [regionsA, regionsB] = both.map(regionsOf)
  result.regions = JSON.stringify(regionsA) === JSON.stringify(regionsB) ? null : { older: regionsA, newer: regionsB }
  result.gpu = b.gpuActive

  // ---- the same buttons ---------------------------------------------------
  const presses = buttonsFor(seed, frames + TURNS * TURN + 30 + after, opening)
  // Nor has a build linked before the host took sticks a way to be given one,
  // and then neither of the two is: they are compared on the same input.
  const takeSticks = both.every((core) => core.module._rl_set_analog)
  const step = (core, frame) => {
    core.setInput(0, presses[frame].buttons)
    if (takeSticks) core.setAnalog(0, 0, ...presses[frame].stick)
    core.runFrame()
    return core.takeAudio(1 << 20)
  }
  const pictureOf = (core) => {
    const { width, height } = core.picture
    return { width, height, rgba: core.pictureBytes().slice() }
  }
  for (const core of both) core.setGpuReadback(true)
  const pictures = { same: 0, close: 0, apart: 0, firstApart: null }
  const sound = { same: 0, firstApart: null, older: 0, newer: 0 }
  const moments = []
  // The buttons may pause a game, and nothing after that would be compared:
  // when the build in use shows nothing new, both are given a press of Start.
  const still = stillness()
  const PRESS = { buttons: 1 << RETROPAD.start, stick: [0, 0] }
  const keepAt = new Set(Array.from({ length: keep }, (_, i) => Math.round(((i + 0.5) * frames) / keep)))
  let toKeep = 0
  for (let frame = 0; frame < frames; frame++) {
    let which = 'older'
    let heardA
    let heardB
    try {
      heardA = step(a, frame)
      which = 'newer'
      heardB = step(b, frame)
    } catch (error) {
      result.stopped = `the ${which} build stopped at frame ${frame + 1}: ${error?.message ?? error}`
      break
    }
    if (a.ended || b.ended) {
      const ended = a.ended ? a : b
      result.stopped = `the ${a.ended ? 'older' : 'newer'} build ended the game at frame ${frame + 1}${ended.lastMessage ? `: ${ended.lastMessage}` : ''}`
      break
    }
    const distance = furthestApart(a.pictureBytes(), b.pictureBytes())
    if (distance === 0) pictures.same++
    else if (distance <= CLOSE) pictures.close++
    else pictures.apart++
    const parts = distance > CLOSE && pictures.firstApart === null
    if (parts) pictures.firstApart = frame + 1
    sound.older += heardA.length / 2
    sound.newer += heardB.length / 2
    if (still(a.pictureBytes())) presses.fill(PRESS, frame + 1, Math.min(frame + 7, frames))
    if (sameBytes(heardA, heardB)) sound.same++
    else if (sound.firstApart === null) sound.firstApart = frame + 1
    if (keepAt.has(frame)) toKeep++
    const keeps = toKeep > 0 && (frame === frames - 1 || !isBlank(a.pictureBytes()))
    if (keeps) toKeep--
    if (parts || keeps) moments.push({ frame: frame + 1, older: pictureOf(a), newer: pictureOf(b) })
    if (frame % 8 === 7) await breathe()
    if (frame % 600 === 599) tell(`${frame + 1} of ${frames} frames compared`)
  }
  result.pictures = pictures
  result.sound = sound
  result.moments = moments
  if (result.stopped) {
    result.said = said
    return result
  }

  // ---- what each holds after them -----------------------------------------
  // A core may list two regions of one name: a region is the same one when its
  // place and its size are too.
  const placeOf = (region) => `${region.name} at ${region.start}, ${region.length}`
  const placesA = regionsA.map(placeOf)
  result.memory = regionsB.flatMap((region, i) => {
    const j = placesA[i] === placeOf(region) ? i : placesA.indexOf(placeOf(region))
    if (j < 0) return []
    return [{
      name: region.name, bytes: region.length,
      differing: differingBytes(a.readRegion(j, 0, region.length), b.readRegion(i, 0, region.length)),
    }]
  })
  const [saveA, saveB] = both.map((core) => core.memory(0)?.slice() ?? new Uint8Array(0))
  result.save = { older: saveA.length, newer: saveB.length, same: sameBytes(saveA, saveB) }

  // ---- how long a frame takes ---------------------------------------------
  tell('measuring how long a frame takes')
  for (const core of both) core.setGpuReadback(false)
  const took = [[], []]
  try {
    for (let turn = 0; turn < TURNS; turn++) {
      // The one that goes first changes, so neither is always the one the
      // processor's cache is cold for.
      for (const which of turn % 2 ? [1, 0] : [0, 1]) {
        const from = performance.now()
        for (let i = 0; i < TURN; i++) step(both[which], frames + turn * TURN + i)
        took[which].push((performance.now() - from) / TURN)
        await breathe()
      }
    }
    result.speed = { older: median(took[0]), newer: median(took[1]) }
  } catch (error) {
    result.stopped = `a build stopped after the ${frames} frames compared, while its speed was measured: ${error?.message ?? error}`
    result.said = said
    return result
  }
  for (const core of both) core.setGpuReadback(true)

  // ---- a state of the build in use, opened in the other --------------------
  tell('opening a state of the build in use in the new one')
  const from = frames + TURNS * TURN
  const state = a.saveState()
  const own = b.saveState()
  result.state = { older: state.length, newer: own.length, same: sameBytes(state, own) }
  // The newer one is somewhere else when the state arrives.
  for (let i = 0; i < 30; i++) step(b, from + i)
  await soFar({ ...result, state: { ...result.state, stopped: 'it never finished a frame again' }, said })
  let loads = false
  try {
    loads = b.loadState(state)
  } catch (error) {
    result.state.stopped = String(error?.message ?? error)
  }
  result.state.loads = loads
  if (loads) {
    Object.assign(result.state, { frames: after, sameAfter: 0, closeAfter: 0, firstApartAfter: null })
    for (let i = 0; i < after; i++) {
      step(a, from + 30 + i)
      try {
        step(b, from + 30 + i)
      } catch (error) {
        result.state.stopped = `it stopped ${i + 1} frames later: ${error?.message ?? error}`
        break
      }
      const distance = furthestApart(a.pictureBytes(), b.pictureBytes())
      if (distance === 0) result.state.sameAfter++
      else if (distance <= CLOSE) result.state.closeAfter++
      else if (result.state.firstApartAfter === null) result.state.firstApartAfter = i + 1
      if (i % 8 === 7) await breathe()
    }
  }
  result.said = said
  return result
}

/** The result as lines a person reads, in the order that matters for a decision. */
export function linesOf(result) {
  const lines = [`${result.versions[0]} → ${result.versions[1]}`]
  const percent = (count, total) => `${count} of ${total}`
  if (result.stopped) lines.push(`STOPPED: ${result.stopped}`)
  const { pictures, sound } = result
  const seen = pictures.same + pictures.close + pictures.apart
  lines.push(pictures.apart
    ? `pictures: ${percent(pictures.same + pictures.close, seen)} the same, the first apart at frame ${pictures.firstApart}`
    : `pictures: the same in all ${seen} frames${pictures.close ? ` (${pictures.close} with colours up to ${CLOSE} apart)` : ''}`)
  lines.push(sound.firstApart === null
    ? `sound: the same in all ${seen} frames`
    : `sound: the same in ${percent(sound.same, seen)}, the first apart at frame ${sound.firstApart}${sound.older === sound.newer ? '' : ` (${sound.older} samples against ${sound.newer})`}`)
  if (result.memory) {
    const apart = result.memory.filter((region) => region.differing)
    lines.push(result.memory.length === 0 ? 'memory: the core lists none'
      : apart.length ? `memory: ${apart.map((region) => `${region.name || 'a region'} has ${region.differing} of ${region.bytes} bytes apart`).join(', ')}`
        : `memory: the same bytes in all ${result.memory.length} regions`)
  }
  if (result.save) {
    const { older, newer, same } = result.save
    lines.push(older === newer
      ? older ? `save memory: ${older} bytes in both, ${same ? 'the same' : 'with other contents'}` : 'save memory: none'
      : `SAVE MEMORY: ${older} bytes before, ${newer} now`)
  }
  if (result.state) {
    const { state } = result
    const size = state.older === state.newer ? `${state.newer} bytes in both${state.same ? ', the same' : ''}` : `${state.older} bytes before, ${state.newer} now`
    lines.push(`state: ${size}`)
    lines.push(state.stopped ? `A STATE OF THE BUILD IN USE STOPS THE NEW ONE: ${state.stopped}`
      : !state.loads ? 'A STATE OF THE BUILD IN USE DOES NOT OPEN IN THE NEW ONE'
        : state.sameAfter + state.closeAfter === state.frames ? `a state of the build in use opens in the new one, and the ${state.frames} frames after it are the same`
          : `a state of the build in use opens in the new one; of the ${state.frames} frames after it, ${state.sameAfter + state.closeAfter} are the same, the first apart is number ${state.firstApartAfter}`)
  }
  if (result.speed) {
    const { older, newer } = result.speed
    const change = (newer / older - 1) * 100
    lines.push(`a frame takes ${newer.toFixed(2)} ms, against ${older.toFixed(2)} (${change >= 0 ? '+' : ''}${change.toFixed(0)}%)`)
  }
  for (const fact of result.facts) lines.push(`${fact.what}: ${fact.older} before, ${fact.newer} now`)
  if (result.regions) lines.push(`memory list: ${result.regions.older.length} regions before, ${result.regions.newer.length} now, or other places and sizes`)
  const { added, removed, changed } = result.options
  for (const option of added) lines.push(`new option: ${option}`)
  for (const key of removed) lines.push(`OPTION GONE: ${key}`)
  for (const entry of changed) {
    const parts = []
    if (entry.default) parts.push(`starts as ${entry.default[1]}, not ${entry.default[0]}`)
    if (entry.new.length) parts.push(`new values ${entry.new.join(', ')}`)
    if (entry.gone.length) parts.push(`values gone ${entry.gone.join(', ')}`)
    lines.push(`option ${entry.key}: ${parts.join('; ')}`)
  }
  // A core with files missing may show a screen that says so and go on: the
  // two builds are then the same in a game that never opened.
  const [complaintsA, complaintsB] = [result.said.older, result.said.newer].map((list) => list.filter((line) => line.startsWith(COMPLAINT)))
  const complaint = (words, list) => { if (list.length) lines.push(`${words}: ${list[0].slice(COMPLAINT.length).trim()}${list.length > 1 ? ` (and ${list.length - 1} more)` : ''}`) }
  if (complaintsA.join() === complaintsB.join()) complaint('BOTH BUILDS COMPLAIN', complaintsA)
  else {
    complaint('the build in use complains', complaintsA)
    complaint('THE NEW BUILD COMPLAINS', complaintsB)
  }
  return lines
}
