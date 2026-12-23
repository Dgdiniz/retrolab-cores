// The comparison of two builds, on machines made here: each is a few numbers
// that change with the buttons, and one of them may be made to go wrong.
//
// usage: node --test tools/update/side_by_side.test.mjs
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { buttonsFor, furthestApart, isBlank, linesOf, optionsApart, sideBySide, stillness } from './side_by_side.mjs'

/** A machine whose picture, sound and memory follow from the buttons pressed so far. */
class FakeCore {
  static async create(createModule, { moduleOptions }) {
    const core = new FakeCore()
    core.how = await createModule({})
    for (const words of core.how.complains ?? []) moduleOptions.printErr(`[core error] ${words}`)
    core.sum = 0
    core.frame = 0
    core.buttons = 0
    return core
  }
  get module() { return { _rl_debug_region_count: () => 2 } }
  get info() { return { library: 'Fake', version: this.how.version ?? '1', fps: 60, sampleRate: this.how.rate ?? 32000 } }
  get options() { return this.how.options ?? [{ key: 'sound', spec: 'Sound; on|off', value: 'on' }] }
  // Two regions of one name, as a console with two banks lists.
  get memoryRegions() { return [{ name: 'RAM', start: 0, length: 4 }, { name: 'RAM', start: 4096, length: 4 }] }
  get gpuActive() { return false }
  get ended() { return this.how.endsAt === this.frame }
  get lastMessage() { return 'it is over' }
  setGpuReadback() {}
  setInput(port, buttons) { this.buttons = buttons }
  setAnalog() {}
  runFrame() {
    this.frame++
    if (this.frame === this.how.stopsAt) throw new Error('unreachable')
    const start = (this.buttons & (1 << 3)) !== 0
    if (this.frame === this.how.pausesAt) this.paused = true
    else if (start && !this.startWas) this.paused = false
    this.startWas = start
    if (this.paused) {
      this.how.stood = (this.how.stood ?? 0) + 1
      return
    }
    this.sum = (this.sum * 31 + this.buttons + 1) % 65521
  }
  get off() { return this.how.partsAt && this.frame >= this.how.partsAt ? this.how.by ?? 100 : 0 }
  get picture() { return { width: 2, height: 1 } }
  pictureBytes() {
    if (this.how.blankUntil && this.frame < this.how.blankUntil) return Uint8Array.of(7, 7, 7, 255, 7, 7, 7, 0)
    return Uint8Array.of(this.sum & 127, 1, this.off, 255, this.sum >> 9, 0, 0, 255)
  }
  takeAudio() { return Float32Array.of(this.sum / 65521, this.off) }
  readRegion(index) { return Uint8Array.of(index, this.sum & 255, this.sum >> 8, this.off) }
  memory() { return this.how.save === undefined ? null : new Uint8Array(this.how.save) }
  saveState() { return Uint8Array.from([this.sum & 255, this.sum >> 8, ...new Array(this.how.longer ?? 0).fill(0)]) }
  loadState(bytes) {
    if (this.how.refuses) return false
    this.sum = bytes[0] | (bytes[1] << 8)
    return true
  }
}

const compare = (older, newer, rest = {}) => sideBySide({
  HostedCore: FakeCore, older: async () => older, newer: async () => newer,
  contentOf: () => ({ game: new Uint8Array(1), name: 'x.bin', files: {}, siblings: {} }), frames: 1200, after: 100, ...rest,
})

test('two builds that are the same machine differ in nothing', async () => {
  const result = await compare({ save: 8 }, { save: 8, version: '2' })
  assert.deepEqual(result.pictures, { same: 1200, close: 0, apart: 0, firstApart: null })
  assert.equal(result.sound.firstApart, null)
  assert.deepEqual(result.memory.map((region) => region.differing), [0, 0])
  assert.deepEqual(result.save, { older: 8, newer: 8, same: true })
  assert.equal(result.state.sameAfter, 100)
  assert.deepEqual(result.facts, [])
  const lines = linesOf(result)
  assert.equal(lines[0], 'Fake 1 → Fake 2')
  assert.ok(lines.includes('memory: the same bytes in all 2 regions'))
  assert.ok(lines.includes('a state of the build in use opens in the new one, and the 100 frames after it are the same'))
})

test('pictures that part are counted, the first is named, and both are kept to look at', async () => {
  const result = await compare({}, { partsAt: 701 })
  assert.equal(result.pictures.firstApart, 701)
  assert.equal(result.pictures.apart, 500)
  assert.equal(result.moments.length, 5)
  assert.equal(result.moments.find((moment) => moment.frame === 701).newer.rgba[2], 100)
  assert.ok(linesOf(result).includes('pictures: 700 of 1200 the same, the first apart at frame 701'))
})

test('a picture is kept when the screen shows something, late rather than blank', async () => {
  const framesOf = (result) => result.moments.map((moment) => moment.frame)
  assert.deepEqual(framesOf(await compare({}, {})), [151, 451, 751, 1051])
  assert.deepEqual(framesOf(await compare({ blankUntil: 700 }, { blankUntil: 700 })), [700, 701, 751, 1051])
  assert.deepEqual(framesOf(await compare({ blankUntil: 5000 }, { blankUntil: 5000 })), [1200])
  assert.ok(isBlank(Uint8Array.of(1, 2, 3, 255, 1, 2, 3, 0)))
  assert.ok(!isBlank(Uint8Array.of(1, 2, 3, 255, 1, 2, 4, 255)))
})

test('a colour a little off is the same picture', async () => {
  const result = await compare({}, { partsAt: 1, by: 8 })
  assert.deepEqual([result.pictures.close, result.pictures.apart], [1200, 0])
})

test('what loses a player something is said out loud', async () => {
  assert.ok(linesOf(await compare({ save: 8 }, { save: 16 })).includes('SAVE MEMORY: 8 bytes before, 16 now'))
  assert.ok(linesOf(await compare({}, { refuses: true })).includes('A STATE OF THE BUILD IN USE DOES NOT OPEN IN THE NEW ONE'))
  assert.match(linesOf(await compare({}, { stopsAt: 400 }))[1], /^STOPPED: the newer build stopped at frame 400: unreachable$/)
  assert.match(linesOf(await compare({}, { endsAt: 40 }))[1], /^STOPPED: the newer build ended the game at frame 40: it is over$/)
  assert.match(linesOf(await compare({}, { stopsAt: 1250 }))[1], /^STOPPED: a build stopped after the 1200 frames compared/)
  // 1200 frames compared, 1200 timed, 30 before the state arrives: it stops in the ones after it.
  assert.ok(linesOf(await compare({}, { stopsAt: 2435 })).includes('A STATE OF THE BUILD IN USE STOPS THE NEW ONE: it stopped 5 frames later: unreachable'))
})

test('a game that only opened to say what it lacks is told from one that plays', async () => {
  const lacks = ['x.1 is required', 'x.2 is required']
  assert.ok(linesOf(await compare({ complains: lacks }, { complains: lacks })).includes('BOTH BUILDS COMPLAIN: x.1 is required (and 1 more)'))
  const lines = linesOf(await compare({ complains: ['an old habit'] }, { complains: ['no such chip'] }))
  assert.deepEqual(lines.slice(-2), ['the build in use complains: an old habit', 'THE NEW BUILD COMPLAINS: no such chip'])
  assert.ok(!linesOf(await compare({}, {})).some((line) => /complain/i.test(line)))
})

test('what is known before the older state is opened is handed over first', async () => {
  const told = []
  const result = await compare({}, {}, { soFar: (known) => { told.push(known) } })
  assert.equal(told.length, 1)
  assert.deepEqual(told[0].pictures, result.pictures)
  assert.equal(told[0].speed, result.speed)
  assert.ok(linesOf(told[0]).includes('A STATE OF THE BUILD IN USE STOPS THE NEW ONE: it never finished a frame again'))
  assert.equal(result.state.stopped, undefined)
})

test('a build that does not start says so, and which', async () => {
  const older = async () => ({})
  const newer = async () => { throw new Error('no memory') }
  await assert.rejects(
    sideBySide({ HostedCore: FakeCore, older, newer, contentOf: () => ({ game: new Uint8Array(1), name: 'x', files: {}, siblings: {} }) }),
    /the newer build did not start the game: no memory/)
})

test('options that came, went or changed are told apart', () => {
  const before = [{ key: 'a', spec: 'A; one|two' }, { key: 'b', spec: 'B; x|y' }, { key: 'c', spec: 'C; on|off' }]
  const after = [{ key: 'a', spec: 'A; two|one|three' }, { key: 'c', spec: 'C, in other words; on|off' }, { key: 'd', spec: 'D; 1|2' }]
  assert.deepEqual(optionsApart(before, after), {
    added: ['d = 1'], removed: ['b'], changed: [{ key: 'a', default: ['one', 'two'], gone: [], new: ['three'] }],
  })
})

test('the buttons are the same for a seed, leave the titles first, and then play', () => {
  const list = buttonsFor(3, 2000)
  assert.equal(list.length, 2000)
  assert.deepEqual(buttonsFor(3, 2000), list)
  assert.notDeepEqual(buttonsFor(4, 2000), list)
  const early = new Set(list.slice(0, 900).map((press) => press.buttons))
  assert.deepEqual([...early].sort((a, b) => a - b), [0, 1 << 3, 1 << 8])
  assert.ok(list.slice(900).some((press) => press.stick[0] !== 0))
  assert.ok(list.slice(900).some((press) => press.buttons & (1 << 7)))
})

test('a game that takes a coin is given one in the opening and with every later Start', () => {
  const list = buttonsFor(3, 6000, ['select', 'start', 'a']).map((press) => press.buttons)
  assert.deepEqual([...new Set(list.slice(0, 900))].sort((a, b) => a - b), [0, 1 << 2, 1 << 3, 1 << 8])
  const pressed = list.slice(900).filter((buttons, i, rest) => (buttons === 1 << 2 || buttons === 1 << 3) && rest[i - 1] !== buttons)
  assert.ok(pressed.length > 2)
  assert.ok(pressed.every((buttons, i) => buttons === (i % 2 ? 1 << 3 : 1 << 2)))
})

test('a paused game is told by its pictures, still or coming back, and one that goes on is not', () => {
  const picture = (n) => Uint8Array.of(n & 255, n >> 8, 0, 255)
  const toldAt = (pictureAt) => {
    const still = stillness(60)
    return Array.from({ length: 200 }, (_, i) => still(picture(pictureAt(i)))).indexOf(true)
  }
  assert.equal(toldAt(() => 5), 59)
  assert.equal(toldAt((i) => i & 8), 59)
  assert.equal(toldAt((i) => i % 30), 59)
  assert.equal(toldAt((i) => (i < 40 ? i : 100 + (i % 20))), 71)
  assert.equal(toldAt((i) => i), -1)
  assert.equal(toldAt((i) => Math.floor(i / 3)), -1)
})

test('a game the buttons paused is given a press of Start, in both builds', async () => {
  const [older, newer] = [{ pausesAt: 950 }, { pausesAt: 950 }]
  const result = await compare(older, newer, { frames: 1800 })
  assert.equal(result.pictures.same, 1800)
  assert.ok(older.stood > 170 && older.stood < 200, `it stood ${older.stood} frames`)
  assert.equal(newer.stood, older.stood)
})

test('two pictures of other sizes are never the same', () => {
  assert.equal(furthestApart(new Uint8Array(4), new Uint8Array(8)), Infinity)
  assert.equal(furthestApart(Uint8Array.of(1, 2, 3, 4), Uint8Array.of(1, 9, 3, 4)), 7)
})
