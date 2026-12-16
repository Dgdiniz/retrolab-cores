// Local lab page for the hosted-core trials: never committed (.git/info/exclude).
//
// Left: a core linked with our own frontend code, driven by the app's frame
// pacer, drawn by the app's WebGL pipeline and heard through the app's sound
// service. Right: the same core in today's package, through the app's runner.
//
// A person plays here with a game of their own (the file picker), a keyboard
// or a controller; an automated run drives the same page through `__lab`.
import { ref } from 'vue'
import { useWebGL } from '@/composables/useWebGL'
import { AudioService } from '@/services/AudioService'
import { LibRetroRunner } from '@/services/LibRetroRunner'
import { unzipBytes } from '@/services/share/zip'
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
  logBox.scrollTop = logBox.scrollHeight
  console.log('[lab]', message)
}
const report = (e: unknown) => log(`ERROR ${e instanceof Error ? (e.stack ?? e.message) : String(e)}`)

async function bytesOf(url: string): Promise<Uint8Array> {
  const response = await fetch(url)
  if (!response.ok) throw new Error(`${url}: HTTP ${response.status}`)
  return new Uint8Array(await response.arrayBuffer())
}

async function sha256(bytes: Uint8Array): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', bytes.slice().buffer)
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('')
}

// ---- the cores this page knows ------------------------------------------------

interface LabCore {
  id: string
  label: string
  /** The hosted module: the core linked with our frontend code. */
  module: string
  /** Today's package of the same core, unpacked, for the side-by-side. */
  today?: { js: string; wasm: string }
  /** File extensions the core takes, lower case, the first ones preferred as the game. */
  extensions: string[]
  bios: boolean
  /** What the BIOS picker says for this core; "BIOS (opcional)" when left out. */
  biosHint?: string
  /** A core that draws with the graphics card: it is given a canvas of its own. */
  gpu?: boolean
}

const PLAYSTATION_FILES = ['cue', 'chd', 'pbp', 'm3u', 'ccd', 'toc', 'exe', 'bin', 'img', 'iso']

const CORES: LabCore[] = [
  {
    id: 'fceumm',
    label: 'NES — FCEUmm',
    module: '/cores-lab/assets/fceumm_rl.mjs',
    today: { js: '/cores-lab/assets/today/fceumm_libretro.js.bin', wasm: '/cores-lab/assets/today/fceumm_libretro.wasm' },
    extensions: ['nes', 'fds', 'unf', 'unif'],
    bios: false,
  },
  {
    id: 'genesis_plus_gx',
    label: 'Mega Drive, Master System, Game Gear — Genesis Plus GX',
    module: '/cores-lab/assets/genesis_plus_gx_rl.mjs',
    today: {
      js: '/cores-lab/assets/today/genesis_plus_gx_libretro.js.bin',
      wasm: '/cores-lab/assets/today/genesis_plus_gx_libretro.wasm',
    },
    extensions: ['md', 'gen', 'smd', 'sms', 'gg', 'sg', 'bin'],
    bios: false,
  },
  {
    id: 'pcsx_rearmed',
    label: 'PlayStation — PCSX ReARMed',
    module: '/cores-lab/assets/pcsx_rearmed_rl.mjs',
    extensions: ['m3u', 'cue', 'chd', 'pbp', 'ccd', 'toc', 'exe', 'img', 'bin'],
    bios: true,
  },
  {
    id: 'geolith',
    label: 'Neo Geo — Geolith (commit b165a0d, with our two patches)',
    module: '/cores-lab/assets/geolith_rl.mjs',
    extensions: ['neo'],
    bios: true,
    biosHint: 'BIOS (required: aes.zip or neogeo.zip)',
  },
  {
    id: 'mednafen_psx_hw',
    label: 'PlayStation — Beetle PSX, drawn by the graphics card (GPU trial)',
    module: '/cores-lab/assets/mednafen_psx_hw_rl.mjs',
    extensions: PLAYSTATION_FILES,
    bios: true,
    biosHint: 'BIOS (required: scph5501.bin for a US game, scph5500 Japan, scph5502 Europe)',
    gpu: true,
  },
  {
    id: 'mednafen_psx',
    label: 'PlayStation — Beetle PSX, drawn in software (to compare)',
    module: '/cores-lab/assets/mednafen_psx_rl.mjs',
    extensions: PLAYSTATION_FILES,
    bios: true,
    biosHint: 'BIOS (required: scph5501.bin for a US game, scph5500 Japan, scph5502 Europe)',
  },
]

const coreSelect = document.getElementById('core') as HTMLSelectElement
for (const core of CORES) coreSelect.append(new Option(core.label, core.id))
const selectedCore = (): LabCore => CORES.find((core) => core.id === coreSelect.value) ?? CORES[0]

// ---- the game the person chose -------------------------------------------------

interface ChosenGame {
  name: string
  bytes: Uint8Array
  /** Files that go beside the game: the tracks a cue sheet names. */
  siblings: Record<string, Uint8Array>
}

let chosen: ChosenGame | null = null
let biosFiles: Record<string, Uint8Array> = {}
const chosenLabel = document.getElementById('chosen')!
const megabytes = (bytes: number) => `${(bytes / 1024 / 1024).toFixed(1)} MB`
const extensionOf = (name: string) => name.slice(name.lastIndexOf('.') + 1).toLowerCase()

/** The file a core boots from among several: by the core's order of preference. */
function pickGame(names: string[], core: LabCore): string | null {
  for (const extension of core.extensions) {
    const match = names.find((name) => extensionOf(name) === extension)
    if (match) return match
  }
  return null
}

async function readChosen(files: File[], core: LabCore): Promise<ChosenGame> {
  const loaded: Record<string, Uint8Array> = {}
  for (const file of files) {
    const bytes = new Uint8Array(await file.arrayBuffer())
    // A cartridge in a zip: take what is inside. A disc image is never unzipped here.
    if (extensionOf(file.name) === 'zip' && !core.bios) {
      for (const entry of await unzipBytes(bytes)) {
        if (!entry.dir) loaded[entry.path.split('/').pop()!] = entry.bytes
      }
    } else {
      loaded[file.name] = bytes
    }
  }
  const name = pickGame(Object.keys(loaded), core)
  if (!name) {
    throw new Error(`no file that ${core.id} opens (${core.extensions.join(', ')}) among: ${Object.keys(loaded).join(', ')}`)
  }
  const { [name]: bytes, ...siblings } = loaded
  return { name, bytes, siblings }
}

/** A fresh copy of the chosen game: a hosted core keeps the bytes it is given. */
function copyOfChosen(): ChosenGame | null {
  if (!chosen) return null
  return {
    name: chosen.name,
    bytes: chosen.bytes.slice(),
    siblings: Object.fromEntries(Object.entries(chosen.siblings).map(([name, bytes]) => [name, bytes.slice()])),
  }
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
      if (callbackMs.length > 20000) callbackMs.splice(0, 10000)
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

// ---- input: keyboard and controllers ----------------------------------------

// RetroPad bit numbers: B 0, Y 1, Select 2, Start 3, Up 4, Down 5, Left 6,
// Right 7, A 8, X 9, L 10, R 11, L2 12, R2 13, L3 14, R3 15.
const KEYS: Record<string, number> = {
  ArrowUp: 4, ArrowDown: 5, ArrowLeft: 6, ArrowRight: 7,
  KeyZ: 0, KeyX: 8, KeyA: 1, KeyS: 9, KeyQ: 10, KeyW: 11,
  Enter: 3, ShiftLeft: 2, ShiftRight: 2,
}
/** A standard-mapping controller's button index → RetroPad bit. */
const PAD_BUTTONS = [0, 8, 1, 9, 10, 11, 12, 13, 2, 3, 14, 15, 4, 5, 6, 7]
const STICK_THRESHOLD = 0.5

let keyboardButtons = 0
/** Buttons an automated run holds; a person's keys and controller add to them. */
let scriptedButtons = 0

window.addEventListener('keydown', (event) => {
  if (event.code === 'F5') { event.preventDefault(); saveStateNow(); return }
  if (event.code === 'F8') { event.preventDefault(); loadStateNow(); return }
  const id = KEYS[event.code]
  if (id === undefined || event.target instanceof HTMLInputElement || event.target instanceof HTMLSelectElement) return
  keyboardButtons |= 1 << id
  event.preventDefault()
})
window.addEventListener('keyup', (event) => {
  const id = KEYS[event.code]
  if (id !== undefined) keyboardButtons &= ~(1 << id)
})
window.addEventListener('blur', () => { keyboardButtons = 0 })

/** What the controller in one slot holds, as RetroPad bits; 0 when none is connected. */
function controllerButtons(slot: number): number {
  const pads = navigator.getGamepads().filter((pad): pad is Gamepad => pad !== null && pad.connected)
  const pad = pads[slot]
  if (!pad) return 0
  let buttons = 0
  for (let i = 0; i < PAD_BUTTONS.length; i++) {
    if (pad.buttons[i]?.pressed) buttons |= 1 << PAD_BUTTONS[i]
  }
  const [x = 0, y = 0] = pad.axes
  if (y < -STICK_THRESHOLD) buttons |= 1 << 4
  if (y > STICK_THRESHOLD) buttons |= 1 << 5
  if (x < -STICK_THRESHOLD) buttons |= 1 << 6
  if (x > STICK_THRESHOLD) buttons |= 1 << 7
  return buttons
}

const playerButtons = (player: number) =>
  player === 0 ? scriptedButtons | keyboardButtons | controllerButtons(0) : controllerButtons(1)

window.addEventListener('gamepadconnected', (event) => log(`controller connected: ${event.gamepad.id}`))

// ---- the hosted core ---------------------------------------------------------

const hostedCanvas = document.getElementById('hosted') as HTMLCanvasElement
const hostedBox = document.getElementById('hosted-box')!
const todayBox = document.getElementById('today-box')!
let hosted: Hosted | null = null
let hostedCore: LabCore = CORES[0]
let hostedLoop = 0
/** Whether the running loop feeds the sound service. */
let hostedWithSound = false
let anchor = 0
const hostedStats = { frameMs: [] as number[], presentMs: [] as number[], framesPerCallback: [] as number[], dropped: 0, frames: 0 }
const audio = new AudioService()
let audioReady = false
let glReady = false
let savedState: Uint8Array | null = null

const webgl = useWebGL(ref(hostedCanvas), () => ({ buffer: hosted!.memoryBuffer }) as WebAssembly.Memory)

// ---- a core that draws with the graphics card -----------------------------------
//
// The core draws in a WebGL 2 context of its own, on a canvas of its own; the
// host leaves each picture on that canvas at the picture's size. The page
// takes it into the app's pipeline in one of two ways:
//   copy:     the canvas is the source of the app's texture (texSubImage2D),
//             a copy from one context to the other inside the browser;
//   readback: the host reads the picture into the module's memory and the app
//             uploads it as it does for a core that draws in software.
type GpuPath = 'copy' | 'readback'
let gpuPath: GpuPath = 'copy'
let gpuCanvas: HTMLCanvasElement | null = null
let appGl: WebGL2RenderingContext | null = null
let appTexture: WebGLTexture | null = null
let copySize = { width: 0, height: 0 }
/** A picture was drawn since the last one went to the screen. */
let freshSincePresent = false
/**
 * Wait for the card after each picture, so the time includes its work. The
 * wait is a read of one pixel of the app's canvas: WebGL's finish() does not
 * wait for the card in every browser (Chrome returns at once).
 */
let finishAfterDraw = false
const syncPixel = new Uint8Array(4)
const gpuStats = { copyMs: [] as number[], finishMs: [] as number[], mappedAt: 0, mappedFrames: 0 }
/** A state kept every few seconds: what a game comes back from after its context is lost. */
let recoveryState: Uint8Array | null = null
let recoveryStateAt = 0
let restoresHandled = 0
let recovering = false
const gpuBox = document.getElementById('gpu-box')

/** The app's own texture, at the picture's size, filled from the core's canvas. */
function copyCanvasToApp(width: number, height: number): void {
  if (!appGl || !appTexture || width !== copySize.width || height !== copySize.height) {
    // The app allocates its texture at this size, then the canvas fills it.
    webgl.uploadFrame(new Uint8ClampedArray(width * height * 4), width, height)
    appGl = hostedCanvas.getContext('webgl2')
    appTexture = appGl!.getParameter(appGl!.TEXTURE_BINDING_2D) as WebGLTexture
    copySize = { width, height }
  }
  const gl = appGl!
  const start = performance.now()
  gl.activeTexture(gl.TEXTURE0)
  gl.bindTexture(gl.TEXTURE_2D, appTexture)
  gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, gl.RGBA, gl.UNSIGNED_BYTE, gpuCanvas!)
  gpuStats.copyMs.push(performance.now() - start)
  if (gpuStats.copyMs.length > 20000) gpuStats.copyMs.splice(0, 10000)
}

function gpuRenderer(): string {
  const gl = gpuCanvas?.getContext('webgl2')
  if (!gl) return 'none'
  const info = gl.getExtension('WEBGL_debug_renderer_info')
  return String(info ? gl.getParameter(info.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER))
}

function setGpuPath(path: GpuPath): void {
  gpuPath = path
  hosted?.setGpuReadback(path === 'readback')
  copySize = { width: 0, height: 0 }
}

/** The browser takes the core's context away, and gives it back a second later. */
function loseGpuContext(): boolean {
  const lose = gpuCanvas?.getContext('webgl2')?.getExtension('WEBGL_lose_context')
  if (!lose) return false
  lose.loseContext()
  log('the core\'s context was taken away; the browser gives it back in a second')
  window.setTimeout(() => lose.restoreContext(), 1000)
  return true
}

/**
 * A core that cannot rebuild what it had on the card after a loss comes back
 * by loading its game again and the last state kept.
 */
async function recoverAfterLoss(): Promise<void> {
  if (recovering || !hosted) return
  recovering = true
  const started = performance.now()
  const state = recoveryState
  const wasRunning = hostedLoop !== 0
  const sound = hostedWithSound
  try {
    await hostedBoot({ coreId: hostedCore.id, game: copyOfChosen(), bios: biosFiles })
    const loaded = state ? hosted!.loadState(state) : false
    log(`came back from the lost context in ${(performance.now() - started).toFixed(0)} ms: game loaded again, ${loaded ? `state of ${((performance.now() - recoveryStateAt) / 1000).toFixed(1)} s ago loaded` : 'no state to load'}`)
    if (wasRunning) await hostedStart(sound)
  } finally {
    recovering = false
  }
}

const GPU_SCALES = ['1x(native)', '2x', '4x', '8x']
const sleep = (ms: number) => new Promise((done) => window.setTimeout(done, ms))

/**
 * Measures, from the moment of the game a person is at, each way of taking
 * the picture at each internal resolution: the state is saved, the core is
 * started again at each resolution with that state, and each way runs a few
 * seconds paced by the app's loop. The person's game comes back at the end.
 */
async function measureHere(secondsEach = 4): Promise<Record<string, unknown>> {
  if (!hosted || !hostedCore.gpu || !chosen) throw new Error('play a game with the GPU trial core first')
  const state = hosted.saveState() as Uint8Array
  const scaleSelect = document.getElementById('gpu-scale') as HTMLSelectElement
  const scaleBefore = scaleSelect.value
  const pathBefore = gpuPath
  const finishBefore = finishAfterDraw
  const sound = hostedWithSound
  const results: Record<string, unknown>[] = []
  log('measuring: about a minute; the game comes back where it was')
  try {
    for (const scale of GPU_SCALES) {
      scaleSelect.value = scale
      await hostedBoot({ coreId: hostedCore.id, game: copyOfChosen(), bios: biosFiles })
      if (!hosted!.loadState(state)) throw new Error(`the core refused the state at ${scale}`)
      await hostedStart(false)
      await sleep(1500)
      for (const [path, finish] of [['copy', false], ['copy', true], ['readback', false], ['readback', true]] as const) {
        setGpuPath(path)
        finishAfterDraw = finish
        resetStats()
        gpuStats.copyMs.length = 0
        gpuStats.finishMs.length = 0
        const started = performance.now()
        await sleep(secondsEach * 1000)
        const seconds = (performance.now() - started) / 1000
        const hostedNow = hostedReport()
        const gpuNow = gpuReport()
        const picture = hosted!.picture
        results.push({
          scale,
          path,
          waitForCard: finish,
          picture: `${picture.width}x${picture.height}`,
          framesPerSecond: Number(((hostedNow.frames as number) / seconds).toFixed(2)),
          frameMs: hostedNow.frameMs,
          presentMs: hostedNow.presentMs,
          copyMs: gpuNow.copyMs,
          finishMs: gpuNow.finishMs,
          dropped: hostedNow.dropped,
          callbacksWithTwoOrMore: hostedNow.callbacksWithTwoOrMore,
          verticesKBPerFrame: Math.round((gpuNow.mappedBytesPerFrame as number) / 1024),
        })
        log(`  ${scale.padEnd(10)} ${path.padEnd(8)} ${finish ? 'waiting for the card' : '                    '} ${picture.width}x${picture.height}: ${(results.at(-1)!.framesPerSecond as number).toFixed(1)} frames/s`)
      }
      hostedStop()
    }
  } finally {
    scaleSelect.value = scaleBefore
    finishAfterDraw = finishBefore
    await hostedBoot({ coreId: hostedCore.id, game: copyOfChosen(), bios: biosFiles })
    hosted!.loadState(state)
    setGpuPath(pathBefore)
    if (gpuPathSelect) gpuPathSelect.value = pathBefore
    await hostedStart(sound)
  }
  const measurement = {
    when: new Date().toISOString(),
    browser: navigator.userAgent,
    renderer: gpuRenderer(),
    devicePixelRatio: window.devicePixelRatio,
    core: `${hosted!.info.library} ${hosted!.info.version}`,
    game: chosen.name,
    missingFunctions: hosted!.gpuMissingFunctions,
    results,
  }
  lastMeasurement = measurement
  offerDownload(measurement)
  return measurement
}

let lastMeasurement: Record<string, unknown> | null = null

/** The measurement as a file the person can send. */
function offerDownload(measurement: Record<string, unknown>): void {
  const link = document.getElementById('gpu-download') as HTMLAnchorElement | null
  if (!link) return
  const blob = new Blob([JSON.stringify(measurement, null, 2)], { type: 'application/json' })
  if (link.href.startsWith('blob:')) URL.revokeObjectURL(link.href)
  link.href = URL.createObjectURL(blob)
  const browser = /Edg\//.test(navigator.userAgent) ? 'edge' : /Firefox\//.test(navigator.userAgent) ? 'firefox' : /Chrome\//.test(navigator.userAgent) ? 'chrome' : 'safari'
  link.download = `gpu-trial-${browser}.json`
  link.style.display = ''
  log(`measured: press "Download the measurements" (${link.download})`)
}

/** The few functions the app's sound service asks of a native core. */
function soundSource(core: Hosted): RetroEmulatorAPI {
  return {
    getAudioInfo: () => ({ sample_rate: core.info.sampleRate, channels: 2, bits_per_sample: 16 }),
    getAudioSamplesN: (count: number) => core.takeAudio(count),
    getAudioAvailable: () => core.audioAvailable,
    getAudioRingOverflows: () => BigInt(core.audioDropped),
  } as unknown as RetroEmulatorAPI
}

let shapedAspect = 0
let shapedLines = 0

/** Sizes the two boxes to the picture's shape, and the canvas to twice its lines. */
function shapeBoxes(aspect: number, lines: number): void {
  shapedAspect = aspect
  shapedLines = lines
  const width = Math.round(480 * aspect)
  hostedBox.style.width = `${width}px`
  todayBox.style.width = `${width}px`
  const height = Math.max(480, lines * 2) * Math.min(2, Math.ceil(window.devicePixelRatio || 1))
  webgl.resize(Math.round(height * aspect), height)
}

interface BootInput {
  coreId?: string
  game?: ChosenGame | null
  bios?: Record<string, Uint8Array>
}

async function hostedBoot(input: BootInput = {}): Promise<Record<string, unknown>> {
  hostedStop()
  hosted?.unload()
  // The context of a core that is gone goes with it, instead of waiting to be
  // collected: a browser keeps only so many contexts alive.
  gpuCanvas?.getContext('webgl2')?.getExtension('WEBGL_lose_context')?.loseContext()
  hosted = null
  savedState = null
  hostedCore = CORES.find((core) => core.id === (input.coreId ?? 'fceumm')) ?? CORES[0]
  const { default: createModule } = await import(/* @vite-ignore */ hostedCore.module)
  const game = input.game ?? { name: 'rl-test.nes', bytes: await bytesOf('/cores-lab/assets/rl-test.nes.bin'), siblings: {} }
  const size = game.bytes.length
  // A canvas belongs to the context made on it for life: a new one each time.
  gpuCanvas = hostedCore.gpu ? document.createElement('canvas') : null
  appTexture = null
  copySize = { width: 0, height: 0 }
  recoveryState = null
  restoresHandled = 0
  gpuStats.copyMs.length = 0
  gpuStats.finishMs.length = 0
  if (gpuBox) {
    gpuBox.replaceChildren(...(gpuCanvas ? [gpuCanvas] : []))
  }
  const scale = (document.getElementById('gpu-scale') as HTMLSelectElement | null)?.value ?? '1x(native)'
  const started = performance.now()
  hosted = (await HostedCore.create(createModule, {
    game: game.bytes,
    name: game.name,
    siblings: game.siblings,
    files: input.bios ?? {},
    options: hostedCore.gpu ? [['beetle_psx_hw_internal_resolution', scale]] : [],
    gpuCanvas,
    moduleOptions: { print: (text: string) => console.log(`[${hostedCore.id}]`, text), printErr: (text: string) => console.warn(`[${hostedCore.id}]`, text) },
  })) as Hosted
  const bootMs = performance.now() - started
  hosted.setGpuReadback(gpuPath === 'readback')
  gpuStats.mappedAt = hosted.gpuMappedBytes
  gpuStats.mappedFrames = 0
  const info = hosted.info
  if (hostedCore.gpu) {
    log(hosted.gpuActive
      ? `the core draws with the graphics card: ${gpuRenderer()}, internal resolution ${scale}; ${hosted.gpuMissingFunctions.length} functions it asked for are not offered`
      : 'the core was offered the graphics card and draws in software')
  }
  // Once per canvas, as the app does: a second call would leave the texture's
  // recorded size describing a texture that no longer exists.
  if (!glReady) {
    webgl.initGL()
    glReady = true
  }
  appGl = hostedCanvas.getContext('webgl2')
  followShape()
  if (audioReady) audio.setEmulator(soundSource(hosted))
  resetStats()
  log(`hosted: ${info.library} ${info.version}, ${game.name} (${megabytes(size)}), ${info.baseWidth}x${info.baseHeight}, ${info.fps.toFixed(4)} fps, ${info.sampleRate} Hz, started in ${bootMs.toFixed(1)} ms`)
  return { ...info, bootMs }
}

/** A core may change the picture's shape as a game changes video mode. */
function followShape(): void {
  const info = hosted!.info
  const aspect = info.aspectRatio > 0 ? info.aspectRatio : info.baseWidth / info.baseHeight
  if (Math.abs(aspect - shapedAspect) > 0.001 || info.baseHeight !== shapedLines) shapeBoxes(aspect, info.baseHeight)
}

function present(): void {
  const picture = hosted!.picture
  if (picture.width === 0) return
  if (hosted!.gpuActive && gpuPath === 'copy') {
    // A frame the core did not draw, or a context the browser took away,
    // leaves the app's texture as it was.
    if (freshSincePresent && !hosted!.gpuLost) copyCanvasToApp(picture.width, picture.height)
  } else {
    webgl.uploadFrameFromPtr(picture.pointer, picture.length, picture.width, picture.height)
  }
  freshSincePresent = false
  webgl.drawFrame()
  if (finishAfterDraw && appGl) {
    const start = performance.now()
    appGl.readPixels(0, 0, 1, 1, appGl.RGBA, appGl.UNSIGNED_BYTE, syncPixel)
    gpuStats.finishMs.push(performance.now() - start)
    if (gpuStats.finishMs.length > 20000) gpuStats.finishMs.splice(0, 10000)
  }
}

async function hostedStart(withSound: boolean): Promise<void> {
  if (!hosted || hostedLoop) return
  hostedWithSound = withSound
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
      hosted!.setInput(0, playerButtons(0))
      hosted!.setInput(1, playerButtons(1))
      const start = performance.now()
      hosted!.runFrame()
      hostedStats.frameMs.push(performance.now() - start)
      if (hosted!.picture.fresh) freshSincePresent = true
      if (withSound) audio.sendSamples()
      hostedStats.frames++
      gpuStats.mappedFrames++
    }
    if (hostedCore.gpu && hosted!.gpuActive) {
      // A context the browser gave back: the core comes back from the last state kept.
      if (hosted!.gpuRestores > restoresHandled) {
        restoresHandled = hosted!.gpuRestores
        void recoverAfterLoss().catch(report)
        return
      }
      if (!hosted!.gpuLost && now - recoveryStateAt > 2000) {
        recoveryState = hosted!.saveState() as Uint8Array
        recoveryStateAt = now
      }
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
  if (audioReady) audio.stop()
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

function saveStateNow(): void {
  if (!hosted) return
  savedState = hosted.saveState() as Uint8Array
  log(`state saved: ${savedState.length} bytes, at frame ${hosted.frameCount}`)
}

function loadStateNow(): void {
  if (!hosted || !savedState) return
  log(hosted.loadState(savedState) ? 'state loaded' : 'the core refused the state')
}

// ---- today's package ---------------------------------------------------------

let today: LibRetroRunner | null = null
/** What today's package was last told is held, and what an automated run holds. */
let todayHeld = 0
let todayScripted = 0

async function todayBoot(input: BootInput = {}): Promise<Record<string, unknown>> {
  const core = CORES.find((entry) => entry.id === (input.coreId ?? 'fceumm')) ?? CORES[0]
  if (!core.today) throw new Error(`this page does not carry today's package of ${core.id}: compare in the application`)
  today?.destroy()
  today = null
  // A canvas belongs to one core for life, so each package gets a new one.
  todayBox.innerHTML = '<canvas></canvas>'
  const canvas = todayBox.querySelector('canvas') as HTMLCanvasElement
  const [js, wasm] = await Promise.all([bytesOf(core.today.js), bytesOf(core.today.wasm)])
  const game = input.game ?? { name: 'rl-test.nes', bytes: await bytesOf('/cores-lab/assets/rl-test.nes.bin'), siblings: {} }
  const started = performance.now()
  today = new LibRetroRunner()
  today.setFailureListener((message) => log(`today's package FAILED: ${message}`))
  await today.init({ js, wasm }, canvas, core.id)
  await today.loadRom(game.bytes, game.name)
  todayHeld = 0
  todayScripted = 0
  const bootMs = performance.now() - started
  log(`today's package: ${core.id} started in ${bootMs.toFixed(1)} ms`)
  return { bootMs }
}

function todayApply(buttons: number): void {
  for (let id = 0; id < 16; id++) today!.simulateInput(0, id, (buttons >> id) & 1)
  todayHeld = buttons
}

/** An automated run's buttons; a person's keys and controller add to them. */
function todayHold(buttons: number): void {
  todayScripted = buttons
  todayApply(todayScripted | keyboardButtons | controllerButtons(0))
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

// A person's buttons reach today's package too, so both sides play the same.
window.setInterval(() => {
  if (!today) return
  const buttons = todayScripted | keyboardButtons | controllerButtons(0)
  if (buttons !== todayHeld) todayApply(buttons)
}, 8)

/** What the page measures of a core that draws with the graphics card. */
function gpuReport(): Record<string, unknown> {
  const mappedPerFrame = gpuStats.mappedFrames ? (hosted!.gpuMappedBytes - gpuStats.mappedAt) / gpuStats.mappedFrames : 0
  return {
    active: hosted!.gpuActive,
    renderer: gpuRenderer(),
    path: gpuPath,
    copyMs: summarize(gpuStats.copyMs),
    finishMs: summarize(gpuStats.finishMs),
    mappedBytesPerFrame: mappedPerFrame,
    lost: hosted!.gpuLost,
    restores: hosted!.gpuRestores,
    missingFunctions: hosted!.gpuMissingFunctions.length,
  }
}

function gpuLine(): string {
  if (!hosted!.gpuActive) return 'graphics card: not used, the core draws in software'
  const r = gpuReport()
  const copy = r.copyMs as ReturnType<typeof summarize>
  const finish = r.finishMs as ReturnType<typeof summarize>
  const recent = summarize(gpuStats.copyMs.slice(-600))
  const recentFinish = summarize(gpuStats.finishMs.slice(-600))
  return `graphics card: ${r.renderer} · picture taken by ${gpuPath === 'copy' ? 'copying the core\'s canvas' : 'reading it back into memory'}`
    + (gpuPath === 'copy' && copy.count ? ` · the copy: ${recent.mean.toFixed(3)} ms on average, ${recent.p95.toFixed(3)} ms in the worst 5%` : '')
    + (finish.count ? ` · waiting for the card after drawing: ${recentFinish.mean.toFixed(2)} ms, worst 5% ${recentFinish.p95.toFixed(2)} ms` : '')
    + ` · vertices sent: ${((r.mappedBytesPerFrame as number) / 1024).toFixed(0)} KB a frame`
    + (r.lost ? ' · CONTEXT LOST' : '')
    + (r.restores ? ` · context given back ${r.restores} time(s)` : '')
}

// ---- what a person sees while playing ----------------------------------------

const statsBox = document.getElementById('stats')!
let lastFrames = 0
let lastStatsAt = performance.now()
window.setInterval(() => {
  if (!hosted || !hostedLoop) return
  const now = performance.now()
  const seconds = (now - lastStatsAt) / 1000
  const frames = hostedStats.frames - lastFrames
  lastFrames = hostedStats.frames
  lastStatsAt = now
  const recent = summarize(hostedStats.frameMs.slice(-600))
  const draw = summarize(hostedStats.presentMs.slice(-600))
  followShape()
  const health = audioReady ? audio.audioHealth() : null
  const pads = navigator.getGamepads().filter((pad) => pad?.connected).length
  const picture = hosted.picture
  statsBox.textContent =
    `${hostedCore.id}: ${(frames / seconds).toFixed(1)} frames/s (the core asks for ${hosted.info.fps.toFixed(2)})`
    + ` · a frame: ${recent.mean.toFixed(2)} ms on average, ${recent.p95.toFixed(2)} ms in the worst 5%`
    + ` · drawing: ${draw.mean.toFixed(2)} ms · frames dropped: ${hostedStats.dropped}\n`
    + `picture: ${picture.width}x${picture.height} · core memory: ${megabytes(hosted.memoryBuffer.byteLength)} · controllers: ${pads}`
    + (health
      ? ` · sound: ${health.fillMs.toFixed(0)} ms queued, ${health.underrunsDelta} underruns, ${health.dropsDelta} drops, rate correction ${health.rateCorrectionPpm} ppm`
      : ' · sound: off')
    + (hostedCore.gpu ? `\n${gpuLine()}` : '')
  if (hostedStats.frameMs.length > 20000) hostedStats.frameMs.splice(0, 10000)
  if (hostedStats.presentMs.length > 20000) hostedStats.presentMs.splice(0, 10000)
  if (hostedStats.framesPerCallback.length > 20000) hostedStats.framesPerCallback.splice(0, 10000)
}, 1000)

// ---- controls ---------------------------------------------------------------

const gameInput = document.getElementById('game') as HTMLInputElement
const biosInput = document.getElementById('bios') as HTMLInputElement
const biosLabel = document.getElementById('bios-label')!
const todayButton = document.getElementById('today-go') as HTMLButtonElement

function showCoreChoice(): void {
  const core = selectedCore()
  const bar = document.getElementById('gpu-bar')
  if (bar) bar.style.display = core.gpu ? '' : 'none'
  biosLabel.style.display = core.bios ? '' : 'none'
  biosLabel.firstChild!.textContent = `${core.biosHint ?? 'BIOS (optional)'} `
  todayButton.disabled = !core.today
  todayButton.title = core.today ? '' : "this page does not carry today's package of this core: compare in the application"
  gameInput.accept = [...core.extensions.map((extension) => `.${extension}`), ...(core.bios ? [] : ['.zip'])].join(',')
}
coreSelect.addEventListener('change', () => {
  chosen = null
  gameInput.value = ''
  chosenLabel.textContent = selectedCore().id === 'fceumm'
    ? 'no game chosen: runs the NES test program'
    : 'choose a game'
  showCoreChoice()
})
showCoreChoice()

gameInput.addEventListener('change', () => {
  const files = [...(gameInput.files ?? [])]
  if (files.length === 0) return
  chosenLabel.textContent = 'reading…'
  readChosen(files, selectedCore())
    .then((game) => {
      chosen = game
      const beside = Object.keys(game.siblings).length
      chosenLabel.textContent = `${game.name} (${megabytes(game.bytes.length)})${beside ? `, with ${beside} file(s) beside it` : ''}`
    })
    .catch((e: unknown) => {
      chosen = null
      chosenLabel.textContent = 'could not be read'
      report(e)
    })
})

biosInput.addEventListener('change', () => {
  Promise.all([...(biosInput.files ?? [])].map(async (file) => [file.name, new Uint8Array(await file.arrayBuffer())] as const))
    .then((entries) => {
      biosFiles = Object.fromEntries(entries)
      log(`BIOS: ${Object.keys(biosFiles).join(', ') || 'none'}`)
    })
    .catch(report)
})

const shaderSelect = document.getElementById('shader') as HTMLSelectElement
shaderSelect.append(new Option('none', ''))
for (const key of Object.keys(SHADER_DEFS)) shaderSelect.append(new Option(key, key))
shaderSelect.addEventListener('change', () => {
  webgl.setShader(shaderSelect.value ? SHADER_DEFS[shaderSelect.value as keyof typeof SHADER_DEFS] : null)
})

const gpuPathSelect = document.getElementById('gpu-path') as HTMLSelectElement | null
gpuPathSelect?.addEventListener('change', () => setGpuPath(gpuPathSelect.value as GpuPath))
const gpuFinishBox = document.getElementById('gpu-finish') as HTMLInputElement | null
gpuFinishBox?.addEventListener('change', () => {
  finishAfterDraw = gpuFinishBox.checked
  gpuStats.finishMs.length = 0
})
const gpuShowBox = document.getElementById('gpu-show') as HTMLInputElement | null
gpuShowBox?.addEventListener('change', () => {
  if (gpuBox) gpuBox.style.display = gpuShowBox.checked ? '' : 'none'
})
document.getElementById('gpu-lose')?.addEventListener('click', () => {
  if (!loseGpuContext()) log('no core context to take away')
})
document.getElementById('gpu-measure')?.addEventListener('click', () => {
  measureHere().catch(report)
})

const muteBox = document.getElementById('mute') as HTMLInputElement
muteBox.addEventListener('change', () => { if (audioReady) audio.setMuted(muteBox.checked) })

document.getElementById('hosted-go')!.addEventListener('click', () => {
  const core = selectedCore()
  if (core.id !== 'fceumm' && !chosen) { log('choose a game first'); return }
  hostedBoot({ coreId: core.id, game: copyOfChosen(), bios: biosFiles })
    .then(() => hostedStart(true))
    .then(() => { if (audioReady) audio.setMuted(muteBox.checked) })
    .catch(report)
})
document.getElementById('hosted-stop')!.addEventListener('click', hostedStop)
document.getElementById('hosted-reset')!.addEventListener('click', () => hosted?.reset())
document.getElementById('state-save')!.addEventListener('click', saveStateNow)
document.getElementById('state-load')!.addEventListener('click', loadStateNow)
document.getElementById('fullscreen')!.addEventListener('click', () => { void hostedBox.requestFullscreen() })
todayButton.addEventListener('click', () => {
  const core = selectedCore()
  if (core.id !== 'fceumm' && !chosen) { log('choose a game first'); return }
  todayBoot({ coreId: core.id, game: copyOfChosen() })
    .then(() => today!.start())
    .catch(report)
})

// ---- what an automated run calls --------------------------------------------

const lab = {
  hostedBoot,
  hostedStart,
  hostedStop,
  hostedStep,
  hostedReport,
  hostedHold: (buttons: number) => { scriptedButtons = buttons },
  hostedState: () => Array.from(hosted!.saveState() as Uint8Array),
  hostedLoadState: (bytes: number[]) => hosted!.loadState(new Uint8Array(bytes)),
  hostedStateDigest: () => sha256(hosted!.saveState() as Uint8Array),
  hostedPicture: () => {
    const picture = hosted!.picture
    return { width: picture.width, height: picture.height, rgba: Array.from(hosted!.pictureBytes() as Uint8Array) }
  },
  hostedFrameCount: () => hosted!.frameCount,
  hostedRequests: () => hosted!.requests,
  hostedReboot: async () => hostedBoot(),
  /** Boots a core with a game fetched from an address the page can read. */
  hostedBootFrom: async (coreId: string, url: string, name: string) =>
    hostedBoot({ coreId, game: { name, bytes: await bytesOf(url), siblings: {} } }),
  setShader: (key: string) => webgl.setShader(key ? SHADER_DEFS[key as keyof typeof SHADER_DEFS] : null),
  shaderKeys: () => Object.keys(SHADER_DEFS),
  todayBoot,
  todayBootFrom: async (coreId: string, url: string, name: string) =>
    todayBoot({ coreId, game: { name, bytes: await bytesOf(url), siblings: {} } }),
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
  /** Boots a core with a game and BIOS files fetched from addresses the page can read. */
  hostedBootWith: async (coreId: string, url: string, name: string, bios: Record<string, string>) => {
    // Kept as a person's choice is, so a core that must load its game again finds it.
    chosen = { name, bytes: await bytesOf(url), siblings: {} }
    biosFiles = Object.fromEntries(await Promise.all(Object.entries(bios).map(async ([file, address]) => [file, await bytesOf(address)] as const)))
    return hostedBoot({ coreId, game: copyOfChosen(), bios: biosFiles })
  },
  gpuReport,
  setGpuPath,
  setFinishAfterDraw: (on: boolean) => { finishAfterDraw = on; gpuStats.finishMs.length = 0 },
  loseGpuContext,
  gpuRecovering: () => recovering,
  measureHere,
  lastMeasurement: () => lastMeasurement,
  resetStats,
  sha256: (bytes: number[]) => sha256(new Uint8Array(bytes)),
  cores: () => CORES.map((core) => core.id),
}
;(window as unknown as { __lab: typeof lab }).__lab = lab
log('lab ready')
