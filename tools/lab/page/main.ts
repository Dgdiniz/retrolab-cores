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
const report = (e: unknown) => log(`ERRO ${e instanceof Error ? (e.stack ?? e.message) : String(e)}`)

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
}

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
    label: 'Neo Geo — Geolith (versão de 1 dez, com as nossas duas correções)',
    module: '/cores-lab/assets/geolith_rl.mjs',
    extensions: ['neo'],
    bios: true,
    biosHint: 'BIOS (obrigatória: aes.zip ou neogeo.zip)',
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
    throw new Error(`nenhum arquivo que o ${core.id} abra (${core.extensions.join(', ')}) entre: ${Object.keys(loaded).join(', ')}`)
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

window.addEventListener('gamepadconnected', (event) => log(`controle ligado: ${event.gamepad.id}`))

// ---- the hosted core ---------------------------------------------------------

const hostedCanvas = document.getElementById('hosted') as HTMLCanvasElement
const hostedBox = document.getElementById('hosted-box')!
const todayBox = document.getElementById('today-box')!
let hosted: Hosted | null = null
let hostedCore: LabCore = CORES[0]
let hostedLoop = 0
let anchor = 0
const hostedStats = { frameMs: [] as number[], presentMs: [] as number[], framesPerCallback: [] as number[], dropped: 0, frames: 0 }
const audio = new AudioService()
let audioReady = false
let glReady = false
let savedState: Uint8Array | null = null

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
  hosted = null
  savedState = null
  hostedCore = CORES.find((core) => core.id === (input.coreId ?? 'fceumm')) ?? CORES[0]
  const { default: createModule } = await import(/* @vite-ignore */ hostedCore.module)
  const game = input.game ?? { name: 'rl-test.nes', bytes: await bytesOf('/cores-lab/assets/rl-test.nes.bin'), siblings: {} }
  const size = game.bytes.length
  const started = performance.now()
  hosted = (await HostedCore.create(createModule, {
    game: game.bytes,
    name: game.name,
    siblings: game.siblings,
    files: input.bios ?? {},
    moduleOptions: { print: (text: string) => console.log(`[${hostedCore.id}]`, text), printErr: (text: string) => console.warn(`[${hostedCore.id}]`, text) },
  })) as Hosted
  const bootMs = performance.now() - started
  const info = hosted.info
  // Once per canvas, as the app does: a second call would leave the texture's
  // recorded size describing a texture that no longer exists.
  if (!glReady) {
    webgl.initGL()
    glReady = true
  }
  followShape()
  if (audioReady) audio.setEmulator(soundSource(hosted))
  resetStats()
  log(`cola: ${info.library} ${info.version}, ${game.name} (${megabytes(size)}), ${info.baseWidth}x${info.baseHeight}, ${info.fps.toFixed(4)} qps, ${info.sampleRate} Hz, subiu em ${bootMs.toFixed(1)} ms`)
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
      hosted!.setInput(0, playerButtons(0))
      hosted!.setInput(1, playerButtons(1))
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
  log(`estado salvo: ${savedState.length} bytes, no quadro ${hosted.frameCount}`)
}

function loadStateNow(): void {
  if (!hosted || !savedState) return
  log(hosted.loadState(savedState) ? 'estado carregado' : 'o core recusou o estado')
}

// ---- today's package ---------------------------------------------------------

let today: LibRetroRunner | null = null
/** What today's package was last told is held, and what an automated run holds. */
let todayHeld = 0
let todayScripted = 0

async function todayBoot(input: BootInput = {}): Promise<Record<string, unknown>> {
  const core = CORES.find((entry) => entry.id === (input.coreId ?? 'fceumm')) ?? CORES[0]
  if (!core.today) throw new Error(`a página não tem o pacote de hoje do ${core.id}: compare com o app`)
  today?.destroy()
  today = null
  // A canvas belongs to one core for life, so each package gets a new one.
  todayBox.innerHTML = '<canvas></canvas>'
  const canvas = todayBox.querySelector('canvas') as HTMLCanvasElement
  const [js, wasm] = await Promise.all([bytesOf(core.today.js), bytesOf(core.today.wasm)])
  const game = input.game ?? { name: 'rl-test.nes', bytes: await bytesOf('/cores-lab/assets/rl-test.nes.bin'), siblings: {} }
  const started = performance.now()
  today = new LibRetroRunner()
  today.setFailureListener((message) => log(`pacote de hoje FALHOU: ${message}`))
  await today.init({ js, wasm }, canvas, core.id)
  await today.loadRom(game.bytes, game.name)
  todayHeld = 0
  todayScripted = 0
  const bootMs = performance.now() - started
  log(`pacote de hoje: ${core.id} subiu em ${bootMs.toFixed(1)} ms`)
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
    `${hostedCore.id}: ${(frames / seconds).toFixed(1)} quadros/s (o core pede ${hosted.info.fps.toFixed(2)})`
    + ` · um quadro: ${recent.mean.toFixed(2)} ms em média, ${recent.p95.toFixed(2)} ms nos 5% piores`
    + ` · desenhar: ${draw.mean.toFixed(2)} ms · quadros descartados: ${hostedStats.dropped}\n`
    + `imagem: ${picture.width}x${picture.height} · memória do core: ${megabytes(hosted.memoryBuffer.byteLength)} · controles: ${pads}`
    + (health
      ? ` · som: fila de ${health.fillMs.toFixed(0)} ms, faltas ${health.underrunsDelta}, descartes ${health.dropsDelta}, correção ${health.rateCorrectionPpm} ppm`
      : ' · som: desligado')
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
  biosLabel.style.display = core.bios ? '' : 'none'
  biosLabel.firstChild!.textContent = `${core.biosHint ?? 'BIOS (opcional)'} `
  todayButton.disabled = !core.today
  todayButton.title = core.today ? '' : 'a página não tem o pacote de hoje deste core: compare com o app'
  gameInput.accept = [...core.extensions.map((extension) => `.${extension}`), ...(core.bios ? [] : ['.zip'])].join(',')
}
coreSelect.addEventListener('change', () => {
  chosen = null
  gameInput.value = ''
  chosenLabel.textContent = selectedCore().id === 'fceumm'
    ? 'nenhum jogo escolhido: roda o programa de teste do NES'
    : 'escolha um jogo'
  showCoreChoice()
})
showCoreChoice()

gameInput.addEventListener('change', () => {
  const files = [...(gameInput.files ?? [])]
  if (files.length === 0) return
  chosenLabel.textContent = 'lendo…'
  readChosen(files, selectedCore())
    .then((game) => {
      chosen = game
      const beside = Object.keys(game.siblings).length
      chosenLabel.textContent = `${game.name} (${megabytes(game.bytes.length)})${beside ? `, com ${beside} arquivo(s) ao lado` : ''}`
    })
    .catch((e: unknown) => {
      chosen = null
      chosenLabel.textContent = 'não deu para ler'
      report(e)
    })
})

biosInput.addEventListener('change', () => {
  Promise.all([...(biosInput.files ?? [])].map(async (file) => [file.name, new Uint8Array(await file.arrayBuffer())] as const))
    .then((entries) => {
      biosFiles = Object.fromEntries(entries)
      log(`BIOS: ${Object.keys(biosFiles).join(', ') || 'nenhuma'}`)
    })
    .catch(report)
})

const shaderSelect = document.getElementById('shader') as HTMLSelectElement
shaderSelect.append(new Option('nenhum', ''))
for (const key of Object.keys(SHADER_DEFS)) shaderSelect.append(new Option(key, key))
shaderSelect.addEventListener('change', () => {
  webgl.setShader(shaderSelect.value ? SHADER_DEFS[shaderSelect.value as keyof typeof SHADER_DEFS] : null)
})

const muteBox = document.getElementById('mute') as HTMLInputElement
muteBox.addEventListener('change', () => { if (audioReady) audio.setMuted(muteBox.checked) })

document.getElementById('hosted-go')!.addEventListener('click', () => {
  const core = selectedCore()
  if (core.id !== 'fceumm' && !chosen) { log('escolha um jogo primeiro'); return }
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
  if (core.id !== 'fceumm' && !chosen) { log('escolha um jogo primeiro'); return }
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
  resetStats,
  sha256: (bytes: number[]) => sha256(new Uint8Array(bytes)),
  cores: () => CORES.map((core) => core.id),
}
;(window as unknown as { __lab: typeof lab }).__lab = lab
log('laboratório pronto')
