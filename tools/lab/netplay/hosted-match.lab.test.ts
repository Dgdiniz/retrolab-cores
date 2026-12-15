// A match of two players through the app's own netplay engine, each side
// running a hosted core (a libretro core linked with our frontend code), over
// the engine's fake network with latency, jitter and loss.
//
// usage, from the app folder:
//   RL_MODULE=<module.mjs> RL_GAME=<game file> [RL_FRAMES=3600] [RL_LATENCY=60] \
//     [RL_SYSTEM=<bios file>,<another>] \
//     npx vitest run --config cores-lab/vitest.lab.config.ts cores-lab/netplay
//
// Both sides are given one calendar clock, held, as a session gives its two
// sides: a core that emulates a clock then starts the same on both.
import { appendFileSync, readFileSync } from 'node:fs'
import { basename, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
import { describe, expect, it } from 'vitest'
import { NetplayEngine } from '@/services/netplay/NetplayEngine'
import { FakeNetwork } from '@/services/netplay/adapters/fake-network'
import type { EmulatorAdapter } from '@/services/netplay/adapters/types'
import { NETPLAY_PROTOCOL_VERSION, type HandshakeManifest, type Region } from '@/services/netplay/core/types'
// @ts-expect-error plain JavaScript module, copied from the libretrolab repository
import { HostedCore } from '../assets/hosted-core.mjs'

type Hosted = InstanceType<typeof HostedCore>

const FRAME_MS = 1000 / 60
const modulePath = resolve(process.env.RL_MODULE ?? '')
const gamePath = resolve(process.env.RL_GAME ?? '')
const FRAMES = Number(process.env.RL_FRAMES ?? '3600')
const LATENCY = Number(process.env.RL_LATENCY ?? '60')
const LOSS = Number(process.env.RL_LOSS ?? '0.02')

/** The engine's emulator, over a hosted core. */
class HostedEmulator implements EmulatorAdapter {
  frame = 0
  presented = 0
  headless = 0
  private readonly boot: Uint8Array

  constructor(private readonly core: Hosted, private readonly buildId: string) {
    core.setShortLivedStates(true)
    this.boot = this.saveState()
  }

  /** What was held when each frame last ran, and the state it left: for finding a difference. */
  readonly ran = new Map<number, { held: [number, number]; hash: bigint; headless: boolean }>()
  private held: [number, number] = [0, 0]

  setInput(player: number, buttons: number): void {
    this.held[player] = buttons
    this.core.setInput(player, buttons)
  }
  runFrame(): void {
    this.core.runFrame()
    this.core.takeAudio(1 << 20)
    this.note(false)
    this.frame++
    this.presented++
  }
  runFrameHeadless(): void {
    this.core.runFrameHeadless()
    this.note(true)
    this.frame++
    this.headless++
  }
  private note(headless: boolean): void {
    if (process.env.RL_TRACE && this.calls.length < 60) this.calls.push(`${headless ? 'again' : 'run'} ${this.frame} held ${this.held}`)
    // The last time a frame ran is the one that stays: after a rollback, the corrected one.
    this.ran.set(this.frame, { held: [this.held[0], this.held[1]], hash: this.core.stateHash() as bigint, headless })
  }
  rawState(): Uint8Array { return this.core.saveState() as Uint8Array }
  /** The core's state with the frame number in front: a load brings the frame back too. */
  saveState(): Uint8Array {
    const state = this.core.saveState() as Uint8Array
    const out = new Uint8Array(4 + state.length)
    new DataView(out.buffer).setUint32(0, this.frame, true)
    out.set(state, 4)
    return out
  }
  readonly calls: string[] = []
  loadState(state: Uint8Array): void {
    if (process.env.RL_TRACE) this.calls.push(`load(${state.length} bytes, frame ${new DataView(state.buffer, state.byteOffset, 4).getUint32(0, true)}) at ${this.frame}`)
    this.frame = new DataView(state.buffer, state.byteOffset, 4).getUint32(0, true)
    if (!this.core.loadState(state.subarray(4))) throw new Error('the core refused the state')
  }
  /** Power on: the state the instance had before its first frame. */
  reset(): void {
    if (process.env.RL_TRACE) this.calls.push(`reset at ${this.frame}`)
    this.loadState(this.boot)
  }
  getStateHash(): bigint { return this.core.stateHash() as bigint }
  getFrameNumber(): number { return this.frame }
  setRegion(_region: Region): void {}
  getRegion(): Region { return 'ntsc' }
  getBuildId(): string { return this.buildId }
}

function manifest(buildId: string): HandshakeManifest {
  return {
    netplayProtocolVersion: NETPLAY_PROTOCOL_VERSION,
    romHash: 'the-same-game',
    system: 'nes',
    coreId: 'hosted',
    // A hosted core is driven the way a native core is: one frame at a time.
    backend: 'native',
    region: 'ntsc',
    coreBuildId: buildId,
    saveStateVersion: 1,
    inputMappingVersion: 1,
    stateHashVersion: 1,
    startFrame: 0,
    netcode: 'rollback',
    inputDelay: 2,
  }
}

async function flushMicrotasks(): Promise<void> {
  for (let i = 0; i < 8; i++) await Promise.resolve()
  await new Promise<void>((done) => setTimeout(done, 0))
}

// RetroPad bits: the pad, B, A, Start. Changing often, so guesses are wrong often.
const HOST_HOLDS = [0, 1 << 7, (1 << 7) | (1 << 8), 1 << 8, 1 << 6, (1 << 6) | (1 << 0), 1 << 3, 0, 1 << 4, 1 << 5]
const GUEST_HOLDS = [0, 1 << 6, 1 << 0, (1 << 7) | (1 << 0), 1 << 8, 0, 1 << 5, 1 << 3]
const holds = (frame: number) => ({
  host: HOST_HOLDS[Math.floor(frame / 7) % HOST_HOLDS.length],
  guest: GUEST_HOLDS[Math.floor(frame / 5) % GUEST_HOLDS.length],
})

describe('a match of two hosted cores through the app\'s netplay engine', () => {
  it(`plays ${FRAMES} frames and stays together`, async () => {
    const game = readFileSync(gamePath)
    const { default: createModule } = await import(/* @vite-ignore */ pathToFileURL(modulePath).href)
    const quiet = { print() {}, printErr() {} }
    const files = Object.fromEntries(
      (process.env.RL_SYSTEM ?? '').split(',').filter(Boolean).map((path) => [basename(path), new Uint8Array(readFileSync(resolve(path)))]),
    )
    const clock = { startMs: Date.UTC(2026, 0, 1, 12, 0, 0), utcOffsetSeconds: 0, held: true }
    const boot = async () => (await HostedCore.create(createModule, {
      game: new Uint8Array(game), name: basename(gamePath), files, clock, moduleOptions: quiet,
      // RL_DRAW_AGAIN=1: for a core in which the picture is part of the machine.
      drawFramesRunAgain: process.env.RL_DRAW_AGAIN === '1',
    })) as Hosted
    const hostCore = await boot()
    const guestCore = await boot()
    const buildId = `${hostCore.info.library} ${hostCore.info.version}`
    const hostEmu = new HostedEmulator(hostCore, buildId)
    const guestEmu = new HostedEmulator(guestCore, buildId)

    const net = new FakeNetwork({ latencyMs: LATENCY, jitterMs: Number(process.env.RL_JITTER ?? "8"), lossRate: LOSS, seed: 4 })
    const config = { probeRounds: 0 }
    const host = new NetplayEngine({
      adapters: { signaling: net.signaling('host'), transport: net.transport('host'), clock: net.clock(), emulator: hostEmu },
      localManifest: manifest(buildId),
      config,
    })
    const guest = new NetplayEngine({
      adapters: { signaling: net.signaling('guest'), transport: net.transport('guest'), clock: net.clock(), emulator: guestEmu },
      localManifest: manifest(buildId),
      config,
    })
    const desyncs = { host: [] as number[], guest: [] as number[] }
    const resyncs = { host: [] as number[], guest: [] as number[] }
    const ended: string[] = []
    host.onDesync((frame) => desyncs.host.push(frame))
    guest.onDesync((frame) => desyncs.guest.push(frame))
    host.onResynced((frame) => resyncs.host.push(frame))
    guest.onResynced((frame) => resyncs.guest.push(frame))
    host.onEnd((reason) => ended.push(`host: ${reason}`))
    guest.onEnd((reason) => ended.push(`guest: ${reason}`))

    await host.host('room-1')
    await guest.join('room-1')
    net.pump(0)
    await flushMicrotasks()
    for (let i = 0; i < 500; i++) {
      if (host.status === 'running' && guest.status === 'running') break
      if (host.status === 'ended' || guest.status === 'ended') break
      net.pump(FRAME_MS)
      await flushMicrotasks()
    }
    expect([host.status, guest.status]).toEqual(['running', 'running'])

    const started = performance.now()
    const tick = (hostButtons: number, guestButtons: number) => {
      net.pump(FRAME_MS)
      host.setLocalInput(hostButtons)
      guest.setLocalInput(guestButtons)
      host.tick()
      guest.tick()
    }
    if (process.env.RL_TRACE) {
      const a = hostEmu.rawState(), b = guestEmu.rawState()
      console.log(`TRACE before the first tick: frames ${hostEmu.frame}/${guestEmu.frame}, raw states equal ${Buffer.compare(a, b) === 0}, summaries equal ${hostEmu.getStateHash() === guestEmu.getStateHash()}`)
    }
    for (let frame = 0; frame < FRAMES; frame++) {
      const held = holds(frame)
      tick(held.host, held.guest)
      if (process.env.RL_TRACE && frame < 3) {
        const a = hostEmu.rawState(), b = guestEmu.rawState()
        const view = new DataView(a.buffer, a.byteOffset, a.byteLength)
        const differing: string[] = []
        let at = 16
        while (at + 5 <= a.length) {
          const section = a[at]; const size = view.getUint32(at + 1, true); at += 5
          const end = at + size
          while (at + 8 <= end) {
            const name = String.fromCharCode(a[at], a[at + 1], a[at + 2], a[at + 3]).replace(/\0/g, '')
            const length = view.getUint32(at + 4, true)
            let n = 0
            for (let i = 0; i < length; i++) if (a[at + 8 + i] !== b[at + 8 + i]) n++
            if (n) differing.push(`${section}:${name}(${n}/${length})`)
            at += 8 + length
          }
          at = end
        }
        console.log(`TRACE after tick ${frame}: frames ${hostEmu.frame}/${guestEmu.frame}, raw equal ${Buffer.compare(a, b) === 0}, lengths ${a.length}/${b.length}, differing ${differing.join(' ') || 'none'}; summaries now ${hostEmu.getStateHash()} / ${guestEmu.getStateHash()}; noted for frame 0: ${hostEmu.ran.get(0)?.hash} / ${guestEmu.ran.get(0)?.hash}; noted for frame 1: ${hostEmu.ran.get(1)?.hash} / ${guestEmu.ran.get(1)?.hash}`)
      }
      // Yield now and then: a state transfer (a resync) finishes on a later turn.
      if (frame % 30 === 29) await flushMicrotasks()
    }
    // Both let go of the buttons for a while, and then what is in flight
    // arrives: every frame but the last few has both players' real inputs.
    for (let i = 0; i < 90; i++) {
      tick(0, 0)
      if (i % 30 === 29) await flushMicrotasks()
    }
    for (let i = 0; i < 200; i++) net.pump(FRAME_MS)
    await flushMicrotasks()
    const wallMs = performance.now() - started

    // Frame by frame, the state each side ended with: the same machine.
    const settled = Math.min(hostEmu.frame, guestEmu.frame) - 30
    const differing: number[] = []
    const heldDiffering: number[] = []
    for (let frame = 0; frame < settled; frame++) {
      const a = hostEmu.ran.get(frame)
      const b = guestEmu.ran.get(frame)
      if (!a || !b) continue
      if (a.hash !== b.hash) differing.push(frame)
      if (a.held[0] !== b.held[0] || a.held[1] !== b.held[1]) heldDiffering.push(frame)
    }

    const report = {
      core: buildId,
      game: basename(gamePath),
      frames: { host: hostEmu.frame, guest: guestEmu.frame },
      runAgain: { host: hostEmu.headless, guest: guestEmu.headless },
      desyncs: { host: desyncs.host.length, guest: desyncs.guest.length, first: [...desyncs.host, ...desyncs.guest].sort((a, b) => a - b)[0] ?? null },
      resyncs: { host: resyncs.host.length, guest: resyncs.guest.length },
      ended,
      framesCompared: settled,
      framesWhoseStateDiffers: differing.length,
      firstThatDiffers: differing[0] ?? null,
      framesWhoseButtonsDiffer: heldDiffering.length,
      msPerTickOfBoth: wallMs / (FRAMES + 90),
    }
    console.log(`LAB ${JSON.stringify(report)}`)
    if (process.env.RL_REPORT) appendFileSync(process.env.RL_REPORT, `${JSON.stringify({ latencyMs: LATENCY, loss: LOSS, ...report })}\n`)
    if (process.env.RL_TRACE) {
      const frames = [...hostEmu.ran.keys()].filter((f) => guestEmu.ran.has(f)).sort((a, b) => a - b)
      const first = frames.find((f) => hostEmu.ran.get(f)!.hash !== guestEmu.ran.get(f)!.hash)
      const firstHeld = frames.find((f) => String(hostEmu.ran.get(f)!.held) !== String(guestEmu.ran.get(f)!.held))
      console.log(`TRACE host calls: ${hostEmu.calls.slice(0, 14).join(' | ')}`)
      console.log(`TRACE guest calls: ${guestEmu.calls.slice(0, 14).join(' | ')}`)
      console.log(`TRACE first frame whose state differs: ${first}; first frame whose held buttons differ: ${firstHeld}`)
      for (const f of frames.slice(0, 8)) console.log(`TRACE frame ${f}: host held ${hostEmu.ran.get(f)!.held} ${hostEmu.ran.get(f)!.headless ? 'again' : 'shown'} | guest held ${guestEmu.ran.get(f)!.held} ${guestEmu.ran.get(f)!.headless ? 'again' : 'shown'} | same state ${hostEmu.ran.get(f)!.hash === guestEmu.ran.get(f)!.hash}`)
      if (first !== undefined) for (const f of [first - 1, first, first + 1]) if (hostEmu.ran.has(f)) console.log(`TRACE frame ${f}: host held ${hostEmu.ran.get(f)!.held} | guest held ${guestEmu.ran.get(f)!.held} | same state ${hostEmu.ran.get(f)!.hash === guestEmu.ran.get(f)!.hash}`)
    }

    expect(ended).toEqual([])
    expect(settled).toBeGreaterThan(FRAMES / 2)
    // Both sides ended up running every frame with the same buttons...
    expect(heldDiffering).toEqual([])
    // ...and reached the same machine at every one of them.
    expect(differing).toEqual([])
    // The engine saw no difference between the two sides at any checked frame.
    expect(report.desyncs).toEqual({ host: 0, guest: 0, first: null })
  })
})
