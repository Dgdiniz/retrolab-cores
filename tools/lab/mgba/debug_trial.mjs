// The debug trial on mGBA: registers, memory, single steps and a stop at an
// address, through functions added to the core's libretro port, with the
// page never waiting on the core.
//
// usage: RL_HOST_WEB=<folder> node debug_trial.mjs <module.mjs> <game.gba> [--json <report.json>]
//
// What it checks:
//   - registers and memory blocks can be listed and read;
//   - one step runs one instruction and stays inside the frame;
//   - a run to an address stops there, having run what single steps run;
//   - a run with a budget returns when the budget ends;
//   - the ordinary frame call, made in the middle of a frame, finishes that
//     frame and no more, and a machine that was stepped is the same machine
//     as one that was not;
//   - a state taken in the middle of a frame loads into another instance
//     and goes on the same.
import { createHash } from 'node:crypto'
import { readFileSync, writeFileSync } from 'node:fs'
import { basename, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'

const args = process.argv.slice(2)
const jsonAt = args.indexOf('--json')
const jsonPath = jsonAt >= 0 ? args[jsonAt + 1] : null
const [modulePath, gamePath] = args.filter((a, i) => !a.startsWith('--') && args[i - 1] !== '--json')
const hostWeb = resolve(process.env.RL_HOST_WEB ?? '../libretrolab/host/web')
const { HostedCore } = await import(pathToFileURL(resolve(hostWeb, 'hosted-core.mjs')).href)
const { default: createModule } = await import(pathToFileURL(resolve(modulePath)).href)
const game = readFileSync(resolve(gamePath))
const clock = { startMs: Date.UTC(2026, 0, 1, 12, 0, 0), utcOffsetSeconds: 0, held: true }
const boot = () => HostedCore.create(createModule, {
  game: new Uint8Array(game), name: basename(gamePath), clock, moduleOptions: { print() {}, printErr() {} },
})

/** The debug functions of one instance, as plain JavaScript. */
function debugOf(core) {
  const m = core.module
  const scratch = m._malloc(8)
  const u32 = () => new Uint32Array(m.HEAPU8.buffer, scratch, 2)
  return {
    registers() {
      const list = []
      for (let i = 0; i < m._rl_dbg_register_count(); i++) {
        const ok = m._rl_dbg_register_read(i, scratch)
        list.push({ name: m.UTF8ToString(m._rl_dbg_register_name(i)), width: m._rl_dbg_register_width(i), value: ok ? u32()[0] : null })
      }
      return list
    },
    blocks() {
      const list = []
      for (let i = 0; i < m._rl_dbg_memory_block_count(); i++) {
        list.push({ index: i, name: m.UTF8ToString(m._rl_dbg_memory_block_name(i)), start: m._rl_dbg_memory_block_start(i) >>> 0, size: m._rl_dbg_memory_block_size(i) >>> 0, data: m._rl_dbg_memory_block_data(i) >>> 0 })
      }
      return list
    },
    pc: () => m._rl_dbg_pc() >>> 0,
    read8: (address) => m._rl_dbg_read8(address) & 0xff,
    step: () => m._rl_dbg_step(),
    frame: () => m._rl_dbg_frame_counter() >>> 0,
    runUntil(address, budget, stopAtFrameEnd = false) {
      const ran = m._rl_dbg_run_until(address >>> 0, budget >>> 0, stopAtFrameEnd ? 1 : 0, scratch) >>> 0
      return { ran, reason: { 1: 'address', 2: 'frame', 3: 'budget' }[new Int32Array(m.HEAPU8.buffer, scratch, 1)[0]] }
    },
    /** Everything the machine is, as the debug functions show it: registers and the two work RAMs. */
    digest() {
      const hash = createHash('sha256')
      hash.update(JSON.stringify(this.registers().map((r) => r.value)))
      for (const block of this.blocks()) {
        if (!block.data || !/ram/i.test(block.name) || /video|vram|oam|palette|save|cart/i.test(block.name)) continue
        hash.update(m.HEAPU8.subarray(block.data, block.data + block.size))
      }
      return hash.digest('hex')
    },
  }
}

const results = []
const check = (name, passed, detail = '') => {
  results.push({ name, passed, detail })
  console.log(`  ${passed ? 'ok  ' : 'FAIL'} ${name}${detail ? `: ${detail}` : ''}`)
}
const hex = (n) => `0x${(n >>> 0).toString(16).padStart(8, '0')}`

// ---- registers and memory ----------------------------------------------------
const a = await boot()
const da = debugOf(a)
for (let i = 0; i < 120; i++) a.runFrame()
const registers = da.registers()
const blocks = da.blocks()
console.log(`${a.info.library} ${a.info.version}: ${registers.length} registers, ${blocks.length} memory blocks`)
console.log(`  registers: ${registers.map((r) => `${r.name}=${r.value === null ? '?' : hex(r.value)}`).join(' ')}`)
console.log(`  blocks: ${blocks.map((b) => `${b.name} ${hex(b.start)}+${b.size}${b.data ? '' : ' (no direct bytes)'}`).join('; ')}`)
// The saved status registers exist only in the processor's exception modes:
// outside them the core says it has no value to give.
const unread = registers.filter((r) => r.value === null).map((r) => r.name)
check('registers can be listed and read', registers.length >= 17 && unread.every((name) => name.startsWith('spsr')), `${registers.length}, of which ${unread.length} have no value in the current mode`)
const ram = blocks.find((b) => b.data && /iwram|internal|working/i.test(b.name)) ?? blocks.find((b) => b.data)
const direct = a.module.HEAPU8[ram.data + 16]
check('a memory block read through the bus is the block\'s own bytes', da.read8(ram.start + 16) === direct, `${ram.name} at ${hex(ram.start + 16)}`)

// ---- one step ---------------------------------------------------------------
const frameBefore = da.frame()
const pcBefore = da.pc()
da.step()
check('one step runs one instruction and stays inside the frame', da.frame() === frameBefore && da.pc() !== pcBefore, `${hex(pcBefore)} -> ${hex(da.pc())}`)

// ---- a run to an address ----------------------------------------------------
// One instance walks 6 000 single steps from a frame edge and remembers where it
// was; another, from the same edge, is asked to run to an address of that walk.
const walker = await boot()
const runner = await boot()
const dw = debugOf(walker)
const dr = debugOf(runner)
for (let i = 0; i < 180; i++) { walker.runFrame(); runner.runFrame() }
const trail = []
for (let i = 0; i < 6000; i++) { dw.step(); trail.push(dw.pc()) }
// The address the walk reaches for the first time latest: its first visit is
// the stop. (A game sitting in a short loop offers only early ones.)
const firstVisitOf = new Map()
trail.forEach((pc, index) => { if (!firstVisitOf.has(pc)) firstVisitOf.set(pc, index) })
let target = trail[0]
let firstVisit = 0
for (const [pc, index] of firstVisitOf) if (index > firstVisit) { target = pc; firstVisit = index }
const stop = dr.runUntil(target, 1_000_000)
// The walker goes back to the same place by counting, for the comparison.
const again = await boot()
const dg = debugOf(again)
for (let i = 0; i < 180; i++) again.runFrame()
for (let i = 0; i <= firstVisit; i++) dg.step()
check('a run to an address stops there', stop.reason === 'address' && dr.pc() === target, `${hex(target)} after ${stop.ran} instructions`)
check('and ran what single steps run', stop.ran === firstVisit + 1 && dr.digest() === dg.digest())
const leave = dr.runUntil(target, 50, false)
check('a stop can be left: the next run moves on', leave.ran >= 1)

// ---- a budget ---------------------------------------------------------------
const budget = dr.runUntil(0xfffffff0, 1000)
check('a run with a budget returns when the budget ends', budget.reason === 'budget' && budget.ran === 1000)
const toEdge = dr.runUntil(0xfffffff0, 5_000_000, true)
check('a run can stop at the end of the frame', toEdge.reason === 'frame', `${toEdge.ran} instructions`)

// ---- the ordinary frame call, with stepping in between -----------------------
// One instance only ever makes the ordinary frame call, and remembers the
// machine it had each time the call returned, by the core's frame counter.
// The other runs some instructions by hand before each call. The two are
// compared at the same instants: right after a frame call returns.
//
// No buttons here: the libretro port hands the buttons to the machine at the
// start of a frame call, so instructions run by hand before the call still
// see the previous ones, and that is a difference of input, not of stepping.
const plain = await boot()
const stepped = await boot()
const dp = debugOf(plain)
const ds = debugOf(stepped)
const plainAt = new Map()
for (let i = 0; i < 700; i++) { plain.runFrame(); plainAt.set(dp.frame(), dp.digest()) }
let exactlyOne = true
let machinesAgree = true
let compared = 0
let firstBad = -1
let stepsThatCrossedAFrame = 0
let longestStepCycles = 0
for (let round = 0; round < 400; round++) {
  // Some instructions by hand, stopping short of the frame's end when it comes first.
  const by = round % 3 === 0 ? 0 : 500 + ((round * 7919) % 4000)
  let before = ds.frame()
  if (by) {
    const result = ds.runUntil(0xfffffff0, by, true)
    if (result.reason === 'frame' && result.ran === 1) stepsThatCrossedAFrame++
    before = ds.frame()
  }
  stepped.runFrame()
  // The call finishes the frame the machine was in, and no more.
  if (ds.frame() !== before + 1) exactlyOne = false
  const expected = plainAt.get(ds.frame())
  if (expected === undefined) continue
  compared++
  if (expected !== ds.digest()) { machinesAgree = false; if (firstBad < 0) firstBad = ds.frame() }
}
check('the ordinary frame call, made in the middle of a frame, finishes that frame and no more', exactlyOne)
check('a machine that was stepped is the same machine as one that was not', machinesAgree && compared > 200, firstBad < 0 ? `${compared} frame ends compared` : `first difference at frame ${firstBad}`)
// A processor waiting for an interrupt runs no instruction: one step then
// passes the time until it wakes, which can be most of a frame.
const waiter = await boot()
const dwt = debugOf(waiter)
for (let i = 0; i < 300; i++) waiter.runFrame()
let longSteps = 0
for (let i = 0; i < 20000; i++) {
  const frameBeforeStep = dwt.frame()
  const pcBeforeStep = dwt.pc()
  dwt.step()
  if (dwt.frame() !== frameBeforeStep && dwt.pc() === pcBeforeStep) longSteps++
}
console.log(`  note: of 400 rounds, ${stepsThatCrossedAFrame} began with a single step that reached the frame's end by itself; in 20 000 single steps, ${longSteps} crossed a frame end without moving the program counter (the processor was waiting for an interrupt)`)

// ---- a state taken in the middle of a frame -----------------------------------
const giver = await boot()
const taker = await boot()
const dgv = debugOf(giver)
const dtk = debugOf(taker)
for (let i = 0; i < 200; i++) giver.runFrame()
// How many instructions a whole frame is from here, for comparison.
const whole = await boot()
const dwh = debugOf(whole)
for (let i = 0; i < 200; i++) whole.runFrame()
const wholeFrame = dwh.runUntil(0xfffffff0, 50_000_000, true).ran
dgv.runUntil(0xfffffff0, 3000)
const state = giver.saveState()
taker.loadState(state)
const sameMachine = dtk.digest() === dgv.digest()
// Both are the same distance from the frame's end, and it is less than a frame.
const giverLeft = dgv.runUntil(0xfffffff0, 50_000_000, true)
const takerLeft = dtk.runUntil(0xfffffff0, 50_000_000, true)
check(
  'a state taken in the middle of a frame loads in the middle of that frame',
  sameMachine && giverLeft.reason === 'frame' && takerLeft.ran === giverLeft.ran && giverLeft.ran < wholeFrame && dtk.digest() === dgv.digest(),
  `${giverLeft.ran} instructions were left of a frame of ${wholeFrame}`,
)
let goesOn = true
for (let i = 0; i < 30; i++) {
  giver.runFrame()
  taker.runFrame()
  if (dgv.digest() !== dtk.digest() || dgv.frame() !== dtk.frame()) goesOn = false
}
check('and both go on the same for 30 frames', goesOn)

// ---- what it costs ------------------------------------------------------------
const timed = await boot()
const dt = debugOf(timed)
for (let i = 0; i < 300; i++) timed.runFrame()
let t0 = performance.now()
for (let i = 0; i < 300; i++) timed.runFrame()
const frameMs = (performance.now() - t0) / 300
let instructions = 0
t0 = performance.now()
for (let i = 0; i < 60; i++) instructions += dt.runUntil(0xfffffff0, 50_000_000, true).ran
const steppedFrameMs = (performance.now() - t0) / 60
t0 = performance.now()
for (let i = 0; i < 200_000; i++) dt.step()
const stepFromPageUs = ((performance.now() - t0) / 200_000) * 1000
const costs = {
  frameMs,
  instructionsPerFrame: Math.round(instructions / 60),
  frameBySteppingMs: steppedFrameMs,
  stepInsideTheModuleNs: (steppedFrameMs / (instructions / 60)) * 1e6,
  stepCalledFromThePageUs: stepFromPageUs,
}
console.log(
  `costs: a frame ${frameMs.toFixed(3)} ms; the same frame one instruction at a time, inside the module, ${steppedFrameMs.toFixed(3)} ms `
  + `(${costs.instructionsPerFrame} instructions, ${costs.stepInsideTheModuleNs.toFixed(0)} ns each); one step called from the page ${stepFromPageUs.toFixed(3)} µs`,
)

const failed = results.filter((r) => !r.passed)
if (jsonPath) writeFileSync(resolve(jsonPath), `${JSON.stringify({ core: `${a.info.library} ${a.info.version}`, registers: registers.map((r) => r.name), blocks: blocks.map(({ name, start, size, data }) => ({ name, start, size, direct: !!data })), results, costs, stepsThatCrossedAFrame, longSteps }, null, 2)}\n`)
console.log(failed.length ? `${failed.length} of ${results.length} checks failed` : `all ${results.length} checks passed`)
process.exit(failed.length ? 1 : 0)
