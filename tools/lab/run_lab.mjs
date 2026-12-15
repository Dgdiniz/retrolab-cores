// Drives the lab page in a headless browser and writes what it measured.
//
// usage: node run_lab.mjs <page url> <output directory>
//
// The page puts a core linked with the host beside the same core in the
// package served today, and exposes what both did. Run it from a folder where
// the `playwright` package resolves.
import { mkdirSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { resolve } from 'node:path'

const [url, outDir] = process.argv.slice(2)
if (!url || !outDir) {
  console.error('usage: node run_lab.mjs <page url> <output directory>')
  process.exit(2)
}
mkdirSync(outDir, { recursive: true })
const require = createRequire(resolve(process.cwd(), 'package.json'))
const { chromium } = require('playwright')

const HOLD = 1 << 4 // Up: visible in the test program's picture
const browser = await chromium.launch({
  headless: true,
  args: ['--autoplay-policy=no-user-gesture-required'],
})
const page = await browser.newPage({ viewport: { width: 1100, height: 760 } })
const consoleLines = []
page.on('console', (message) => consoleLines.push(`${message.type()}: ${message.text()}`))
page.on('pageerror', (error) => consoleLines.push(`pageerror: ${error.message}`))

const report = { url, when: new Date().toISOString() }
const call = (body, argument) => page.evaluate(new Function('a', `const lab = window.__lab; return (async () => { ${body} })()`), argument)

try {
  await page.goto(url, { waitUntil: 'load' })
  await page.waitForFunction(() => !!window.__lab, null, { timeout: 60000 })
  report.isolated = await page.evaluate(() => self.crossOriginIsolated)

  // ---- the hosted core, paced by the app's loop, with sound ----------------
  report.hostedInfo = await call('return lab.hostedBoot()')
  await call('lab.hostedHold(a)', HOLD)
  await call('lab.resetStats(); await lab.hostedStart(true)')
  await page.waitForTimeout(12000)
  // Read while it runs: stopping suspends the sound.
  report.hostedPaced = await call('return lab.hostedReport()')
  await page.screenshot({ path: resolve(outDir, 'hosted-running.png') })
  await call('lab.hostedStop()')

  // A shader from the app's own list, drawn over the hosted picture.
  const shaders = await call('return lab.shaderKeys()')
  await call('lab.setShader(a); lab.hostedStep(1, 16)', shaders[0])
  await page.screenshot({ path: resolve(outDir, 'hosted-shader.png') })
  await call('lab.setShader("")')
  report.shaderTried = shaders[0]

  // ---- today's package, from power on, same button held --------------------
  report.todayInfo = await call('return lab.todayBoot()')
  await call('lab.todayHold(a); lab.resetStats(); lab.todayStart()', HOLD)
  await page.waitForTimeout(8000)
  await call('lab.todayPause()')
  await page.waitForTimeout(300)
  report.todayRun = await call('return lab.todayReport()')
  const container = await call('return lab.todayState()')
  const todayFrames = await call('return lab.todayFrameCount()')
  const screenshot = await call('return lab.todayScreenshot()')
  await page.screenshot({ path: resolve(outDir, 'today-paused.png') })
  report.todayFrames = todayFrames
  if (container) {
    writeFileSync(resolve(outDir, 'today-state.bin'), Buffer.from(container))
    report.todayState = {
      bytes: container.length,
      header: Buffer.from(container.slice(0, 8)).toString('latin1'),
      firstBlock: Buffer.from(container.slice(8, 12)).toString('latin1'),
    }
  }
  if (screenshot) writeFileSync(resolve(outDir, 'today-frame.png'), Buffer.from(screenshot))

  // ---- does the hosted core open the state today's package wrote? ----------
  if (container) {
    const core = await call('return lab.unwrapState(a)', container)
    report.todayState.coreBytes = core.length
    report.todayState.coreSha256 = await call('return lab.sha256(a)', core)
    await call('await lab.hostedReboot()')
    report.stateOpens = await call('return lab.hostedLoadState(a)', container)
    report.hostedStateAfterLoad = await call('return lab.hostedStateDigest()')
    report.stateReadsBackIdentical = report.hostedStateAfterLoad === report.todayState.coreSha256
    await call('lab.hostedStep(1, a)', HOLD)
    await page.screenshot({ path: resolve(outDir, 'hosted-after-today-state.png') })

    // ---- the same machine, frame by frame, from power on -------------------
    // Both started with the same button held and nothing else differing, so
    // the hosted core must pass through the very state the package stopped at.
    await call('await lab.hostedReboot()')
    let matchedAt = null
    const window = 40
    const start = Math.max(0, todayFrames - window)
    await call('lab.hostedStep(a.frames, a.buttons)', { frames: start, buttons: HOLD })
    for (let frame = start; frame <= todayFrames + window; frame++) {
      const digest = await call('return lab.hostedStateDigest()')
      if (digest === report.todayState.coreSha256) {
        matchedAt = frame
        break
      }
      await call('lab.hostedStep(1, a)', HOLD)
    }
    report.sameStateFromPowerOn = { todayFrameCounter: todayFrames, hostedFramesRun: matchedAt }
    if (matchedAt !== null) {
      const picture = await call('return lab.hostedPicture()')
      writeFileSync(resolve(outDir, 'hosted-frame.rgba'), Buffer.from(picture.rgba))
      report.hostedPicture = { width: picture.width, height: picture.height }
    }
  }

  // ---- cost of a frame, unpaced ---------------------------------------------
  await call('await lab.hostedReboot()')
  report.hostedUnpaced = await call(`
    const t0 = performance.now(); lab.hostedStep(3000, 16); const total = performance.now() - t0
    return { frames: 3000, msPerFrame: total / 3000 }`)
  report.hostedRequests = await call('return lab.hostedRequests()')
} catch (error) {
  report.error = String(error && error.stack ? error.stack : error)
} finally {
  report.console = consoleLines.slice(-80)
  writeFileSync(resolve(outDir, 'lab-report.json'), `${JSON.stringify(report, null, 2)}\n`)
  await browser.close()
}
console.log(JSON.stringify({ ...report, console: undefined }, null, 2))
if (report.error) process.exit(1)
