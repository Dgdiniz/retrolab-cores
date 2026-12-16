// Drives the lab page with a core that draws with the graphics card, in a
// headless browser, and writes what it saw: the picture taken both ways into
// the app's pipeline, a shader over it, and the core's context taken away and
// given back. A headless browser draws with a software renderer, so the times
// say nothing of a real graphics card; the measurements are a person's, with
// the page's "Measure here" button.
//
// usage: node check_gpu_page.mjs <lab page url> <out dir> <game url> <game file name>
//                                [--bios <url>]... [--core <id>] [--engine chromium|firefox]
//
// The game and the BIOS are fetched by the page, so their addresses are ones
// the page can read. Run it from a folder where the `playwright` package resolves.
import { mkdirSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { basename, resolve } from 'node:path'

const args = process.argv.slice(2)
const [url, outDir, gameUrl, gameName] = args.filter((a, i) => !a.startsWith('--') && !(args[i - 1] ?? '').startsWith('--'))
const every = (name) => args.flatMap((a, i) => (a === `--${name}` ? [args[i + 1]] : []))
const option = (name, fallback) => every(name).at(-1) ?? fallback
if (!url || !outDir || !gameUrl || !gameName) {
  console.error('usage: node check_gpu_page.mjs <lab page url> <out dir> <game url> <game file name> [--bios <url>]... [--core <id>] [--engine chromium|firefox]')
  process.exit(2)
}
const engine = option('engine', 'chromium')
const coreId = option('core', 'mednafen_psx_hw')
const bios = Object.fromEntries(every('bios').map((address) => [basename(address), address]))
mkdirSync(outDir, { recursive: true })

const require = createRequire(resolve(process.cwd(), 'package.json'))
const playwright = require('playwright')
// Without a graphics card, Chromium draws WebGL only with SwiftShader allowed.
const launchArgs = engine === 'chromium' ? ['--enable-unsafe-swiftshader', '--use-gl=angle', '--use-angle=swiftshader'] : []
const browser = await playwright[engine].launch({ headless: true, args: launchArgs })
const page = await browser.newPage({ viewport: { width: 1500, height: 900 } })
const lines = []
page.on('console', (m) => lines.push(`${m.type()}: ${m.text()}`))
page.on('pageerror', (e) => lines.push(`pageerror: ${e.message}`))
const call = (body, a) => page.evaluate(new Function('a', `const lab = window.__lab; return (async () => { ${body} })()`), a)
const shot = (name) => page.screenshot({ path: resolve(outDir, `gpu-${engine}-${name}.png`) })
const report = { engine, coreId, game: gameName }
try {
  await page.goto(url, { waitUntil: 'load' })
  await page.waitForFunction(() => !!window.__lab, null, { timeout: 60000 })
  report.boot = await call('return lab.hostedBootWith(a.coreId, a.gameUrl, a.gameName, a.bios)', { coreId, gameUrl, gameName, bios })
  await call('lab.resetStats(); await lab.hostedStart(false)')
  await page.waitForTimeout(9000)
  report.copy = await call('return { hosted: lab.hostedReport(), gpu: lab.gpuReport() }')
  await shot('copy')
  const shaders = await call('return lab.shaderKeys()')
  report.shader = shaders[0]
  await call('lab.setShader(a)', report.shader)
  await page.waitForTimeout(1500)
  await shot('shader')
  await call('lab.setShader("")')
  await call('lab.setGpuPath("readback"); lab.resetStats()')
  await page.waitForTimeout(3000)
  report.readback = await call('return { hosted: lab.hostedReport(), gpu: lab.gpuReport() }')
  await call('lab.setGpuPath("copy")')
  report.lost = await call('return lab.loseGpuContext()')
  await page.waitForTimeout(6000)
  report.afterLoss = await call('return { hosted: lab.hostedReport(), gpu: lab.gpuReport(), recovering: lab.gpuRecovering() }')
  await shot('after-loss')
  await call('lab.hostedStop()')
} catch (e) {
  report.error = String((e && e.stack) || e)
}
report.log = await page.evaluate(() => document.getElementById('log')?.textContent ?? '').catch(() => '')
report.console = lines.filter((l) => !/does not belong to this context|\[vite\]/.test(l)).slice(-60)
writeFileSync(resolve(outDir, `gpu-${engine}-report.json`), JSON.stringify(report, null, 2))
console.log(report.error ? `FAILED: ${report.error}` : `ok: ${report.log.trim().split('\n').at(-1)}`)
await browser.close()
process.exit(report.error ? 1 : 0)
