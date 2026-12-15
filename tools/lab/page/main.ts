// Local lab page for the hosted-core trials: never committed (.git/info/exclude).
//
// Left: a core linked with our own frontend code, driven by the app's frame
// pacer, drawn by the app's WebGL pipeline and heard through the app's sound
// service. Right: the same core in today's package, through the app's runner.
import { ref } from 'vue'
import { useWebGL } from '@/composables/useWebGL'
import { AudioService } from '@/services/AudioService'
import { LibRetroRunner } from '@/services/LibRetroRunner'
import { SHADER_DEFS } from '@/shaders'
import type { RetroEmulatorAPI } from '@/wasm/types'
import {
  DEFAULT_MAX_CATCH_UP_MS,
  decideFramePacing,
  frameTimeMsFor,
  maxFramesForCatchUp,
  seedAnchor,
} from '@debugger-core/frame-pacing-core'
// @ts-expect-error plain JavaScript module, copied from the libretrolab repository
import { HostedCore, unwrapState } from './assets/hosted-core.mjs'

type Hosted = InstanceType<typeof HostedCore>

const logBox = document.getElementById('log')!
function log(message: string): void {
  logBox.textContent += `${message}\n`
  console.log('[lab]', message)
}

async function bytesOf(url: string): Promise<Uint8Array> {
  const response = await fetch(url)
  if (!response.ok) throw new Error(`${url}: HTTP ${response.status}`)
  return new Uint8Array(await response.arrayBuffer())
}

async function sha256(bytes: Uint8Array): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', bytes.slice().buffer)
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('')
}

// ---- every animation-frame callback is timed --------------------------------

const callbackMs: number[] = []
const nativeRaf = window.requestAnimationFrame.bind(window)
window.requestAnimationFrame = (callback: FrameRequestCallback): number =>
  nativeRaf((time) => {
    const start = performance.now()
    try {
      callback(time)
    } finally {
      callbackMs.push(performance.now() - start)
    }
  })

function summarize(values: number[]): { count: number; mean: number; p50: number; p95: number; max: number } {
  if (values.length === 0) return { count: 0, mean: 0, p50: 0, p95: 0, max: 0 }
  const sorted = [...values].sort((a, b) => a - b)
  const at = (q: number) => sorted[Math.min(sorted.length - 1, Math.floor(q * sorted.length))]
  return {
    count: sorted.length,
    mean: sorted.reduce((a, b) => a + b, 0) / sorted.length,
    p50: at(0.5),
    p95: at(0.95),
    max: sorted[sorted.length - 1],
  }
}

// ---- the hosted core ---------------------------------------------------------

const hostedCanvas = document.getElementById('hosted') as HTMLCanvasElement
let hosted: Hosted | null = null
let hostedButtons = 0
let hostedLoop = 0
let anchor = 0
const hostedStats = { frameMs: [] as number[], presentMs: [] as number[], framesPerCallback: [] as number[], dropped: 0, frames: 0 }
const audio = new AudioService()
let audioReady = false
let glReady = false

const webgl = useWebGL(ref(hostedCanvas), () => ({ buffer: hosted!.memoryBuffer }) as WebAssembly.Memory)

/** The few functions the app's sound service asks of a native core. */
function soundSource(core: Hosted): RetroEmulatorAPI {
  return {
    getAudioInfo: () => ({ sample_rate: core.info.sampleRate, channels: 2, bits_per_sample: 16 }),
    getAudioSamplesN: (count: number) => core.takeAudio(count),
    getAudioAvailable: () => core.audioAvailable,
    getAudioRingOverflows: () => BigInt(core.audioDropped),
  } as unknown as RetroEmulatorAPI
}

async function hostedBoot(): Promise<Record<string, unknown>> {
  const { default: createModule } = await import(/* @vite-ignore */ '/cores-lab/assets/fceumm_rl.mjs')
  const game = await bytesOf('/cores-lab/assets/rl-test.nes.bin')
  const started = performance.now()
  hosted = (await HostedCore.create(createModule, { game, name: 'rl-test.nes' })) as Hosted
  const bootMs = performance.now() - started
  const info = hosted.info
  hostedCanvas.width = info.baseWidth * 2
  hostedCanvas.height = info.baseHeight * 2
  // Once per canvas, as the app does: a second call would leave the texture's
  // recorded size describing a texture that no longer exists.
  if (!glReady) {
    webgl.initGL()
    glReady = true
  }
  log(`hosted: ${info.library} ${info.version}, ${info.baseWidth}x${info.baseHeight}, ${info.fps.toFixed(4)} fps, ${info.sampleRate} Hz, boot ${bootMs.toFixed(1)} ms`)
  return { ...info, bootMs }
}

function present(): void {
  const picture = hosted!.picture
  if (picture.width === 0) return
  webgl.uploadFrameFromPtr(picture.pointer, picture.length, picture.width, picture.height)
  webgl.drawFrame()
}

async function hostedStart(withSound: boolean): Promise<void> {
  if (!hosted || hostedLoop) return
  if (withSound && !audioReady) {
    await audio.init(soundSource(hosted))
    audioReady = true
  }
  if (withSound) audio.start()
  const frameTimeMs = frameTimeMsFor(hosted.info.fps)
  const maxFrames = maxFramesForCatchUp(DEFAULT_MAX_CATCH_UP_MS, frameTimeMs)
  anchor = seedAnchor(performance.now())
  const tick = (now: number) => {
    const pacing = decideFramePacing({ now, anchor, frameTimeMs, maxFrames })
    anchor = pacing.newAnchor
    for (let i = 0; i < pacing.framesToRun; i++) {
      hosted!.setInput(0, hostedButtons)
      const start = performance.now()
      hosted!.runFrame()
      hostedStats.frameMs.push(performance.now() - start)
      if (withSound) audio.sendSamples()
      hostedStats.frames++
    }
    if (pacing.framesToRun > 0) {
      const start = performance.now()
      present()
      hostedStats.presentMs.push(performance.now() - start)
    }
    hostedStats.framesPerCallback.push(pacing.framesToRun)
    hostedStats.dropped += pacing.dropped
    hostedLoop = requestAnimationFrame(tick)
  }
  hostedLoop = requestAnimationFrame(tick)
}

function hostedStop(): void {
  if (hostedLoop) cancelAnimationFrame(hostedLoop)
  hostedLoop = 0
  audio.stop()
}

/** Runs frames one after another, outside the paced loop. */
function hostedStep(frames: number, buttons: number): void {
  for (let i = 0; i < frames; i++) {
    hosted!.setInput(0, buttons)
    hosted!.runFrame()
    hosted!.takeAudio(1 << 20)
  }
  present()
}

function hostedReport(): Record<string, unknown> {
  const perCallback = hostedStats.framesPerCallback
  return {
    frames: hostedStats.frames,
    frameMs: summarize(hostedStats.frameMs),
    presentMs: summarize(hostedStats.presentMs),
    callbacks: perCallback.length,
    callbacksWithNoFrame: perCallback.filter((n) => n === 0).length,
    callbacksWithTwoOrMore: perCallback.filter((n) => n >= 2).length,
    dropped: hostedStats.dropped,
    memoryBytes: hosted ? hosted.memoryBuffer.byteLength : 0,
    audioHealth: audioReady ? audio.audioHealth() : null,
    audioDroppedByQueue: hosted ? hosted.audioDropped : 0,
  }
}

function resetStats(): void {
  hostedStats.frameMs.length = 0
  hostedStats.presentMs.length = 0
  hostedStats.framesPerCallback.length = 0
  hostedStats.dropped = 0
  hostedStats.frames = 0
  callbackMs.length = 0
}

// ---- today's package ---------------------------------------------------------

const todayCanvas = document.getElementById('today') as HTMLCanvasElement
let today: LibRetroRunner | null = null

async function todayBoot(): Promise<Record<string, unknown>> {
  const [js, wasm, game] = await Promise.all([
    bytesOf('/cores-lab/assets/today/fceumm_libretro.js.bin'),
    bytesOf('/cores-lab/assets/today/fceumm_libretro.wasm'),
    bytesOf('/cores-lab/assets/rl-test.nes.bin'),
  ])
  const started = performance.now()
  today = new LibRetroRunner()
  today.setFailureListener((message) => log(`today FAILED: ${message}`))
  await today.init({ js, wasm }, todayCanvas, 'fceumm')
  await today.loadRom(game, 'rl-test.nes')
  const bootMs = performance.now() - started
  log(`today: package booted in ${bootMs.toFixed(1)} ms`)
  return { bootMs }
}

function todayHold(buttons: number): void {
  for (let id = 0; id < 16; id++) today!.simulateInput(0, id, (buttons >> id) & 1)
}

function todayReport(): Record<string, unknown> {
  const module = today?.getModule() as { HEAPU8?: Uint8Array } | null
  // Two callbacks run per frame while the package plays: the package's own
  // loop, and the runner's light presentation meter. The slower half is the
  // package's loop.
  const sorted = [...callbackMs].sort((a, b) => a - b)
  const slowerHalf = sorted.slice(Math.floor(sorted.length / 2))
  return {
    frameCount: today?.getFrameCount() ?? 0,
    callbackMs: summarize(callbackMs),
    slowerHalfMs: summarize(slowerHalf),
    memoryBytes: module?.HEAPU8?.buffer.byteLength ?? 0,
  }
}

// ---- controls ---------------------------------------------------------------

const KEYS: Record<string, number> = { ArrowUp: 4, ArrowDown: 5, ArrowLeft: 6, ArrowRight: 7, KeyZ: 0, KeyX: 8, Enter: 3, ShiftLeft: 2 }
window.addEventListener('keydown', (event) => {
  const id = KEYS[event.code]
  if (id === undefined) return
  hostedButtons |= 1 << id
  event.preventDefault()
})
window.addEventListener('keyup', (event) => {
  const id = KEYS[event.code]
  if (id !== undefined) hostedButtons &= ~(1 << id)
})

const shaderSelect = document.getElementById('shader') as HTMLSelectElement
shaderSelect.append(new Option('no shader', ''))
for (const key of Object.keys(SHADER_DEFS)) shaderSelect.append(new Option(key, key))
shaderSelect.addEventListener('change', () => {
  webgl.setShader(shaderSelect.value ? SHADER_DEFS[shaderSelect.value as keyof typeof SHADER_DEFS] : null)
})

document.getElementById('hosted-go')!.addEventListener('click', () => {
  ;(hosted ? Promise.resolve() : hostedBoot().then(() => undefined))
    .then(() => hostedStart(true))
    .catch((e: unknown) => log(`ERR ${e instanceof Error ? (e.stack ?? e.message) : String(e)}`))
})
document.getElementById('hosted-stop')!.addEventListener('click', hostedStop)
document.getElementById('today-go')!.addEventListener('click', () => {
  todayBoot()
    .then(() => today!.start())
    .catch((e: unknown) => log(`ERR ${e instanceof Error ? (e.stack ?? e.message) : String(e)}`))
})

// ---- what an automated run calls --------------------------------------------

const lab = {
  hostedBoot,
  hostedStart,
  hostedStop,
  hostedStep,
  hostedReport,
  hostedHold: (buttons: number) => { hostedButtons = buttons },
  hostedState: () => Array.from(hosted!.saveState() as Uint8Array),
  hostedLoadState: (bytes: number[]) => hosted!.loadState(new Uint8Array(bytes)),
  hostedStateDigest: () => sha256(hosted!.saveState() as Uint8Array),
  hostedPicture: () => {
    const picture = hosted!.picture
    return { width: picture.width, height: picture.height, rgba: Array.from(hosted!.pictureBytes() as Uint8Array) }
  },
  hostedFrameCount: () => hosted!.frameCount,
  hostedRequests: () => hosted!.requests,
  hostedReboot: async () => { hostedStop(); hosted = null; return hostedBoot() },
  setShader: (key: string) => webgl.setShader(key ? SHADER_DEFS[key as keyof typeof SHADER_DEFS] : null),
  shaderKeys: () => Object.keys(SHADER_DEFS),
  todayBoot,
  todayHold,
  todayStart: () => today!.start(),
  todayPause: () => today!.pause(),
  todayResume: () => today!.resume(),
  todayReport,
  todayFrameCount: () => today!.getFrameCount(),
  todayState: () => {
    const state = today!.getState()
    return state ? Array.from(state) : null
  },
  todayLoadState: (bytes: number[]) => today!.loadState(new Uint8Array(bytes)),
  todayScreenshot: async () => {
    const png = await today!.takeScreenshot({ timeoutMs: 3000 })
    return png ? Array.from(png) : null
  },
  unwrapState: (bytes: number[]) => Array.from(unwrapState(new Uint8Array(bytes)) as Uint8Array),
  resetStats,
  sha256: (bytes: number[]) => sha256(new Uint8Array(bytes)),
}
;(window as unknown as { __lab: typeof lab }).__lab = lab
log('lab ready')
