// Opens a RetroLab site as a visitor with no account, adds a game to the local
// library, starts it, and reports where its core came from and what the
// browser kept of it.
//
// usage: node check_site.mjs <base url> <game file> <output directory>
//
// Run it from a folder where the `playwright` package resolves. The page it
// drives is the application's own: the selectors are that application's.
import { mkdirSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { resolve } from 'node:path'

const [base, game, outDir] = process.argv.slice(2)
mkdirSync(outDir, { recursive: true })
const require = createRequire(resolve(process.cwd(), 'package.json'))
const { chromium } = require('playwright')

const browser = await chromium.launch({ headless: true, args: ['--autoplay-policy=no-user-gesture-required'] })
const context = await browser.newContext({ viewport: { width: 1280, height: 800 } })
const page = await context.newPage()
const report = { base, when: new Date().toISOString(), coreRequests: [], otherCoreHosts: [], loaderLines: [], violations: [], errors: [] }
page.on('request', (request) => {
  const url = request.url()
  if (url.includes('cores.retrolab.games')) report.coreRequests.push(url)
  if (url.includes('emulatorjs')) report.otherCoreHosts.push(url)
})
page.on('console', (message) => {
  const text = message.text()
  if (text.includes('[LibRetroLoader]')) report.loaderLines.push(text)
  if (/Content Security Policy|Refused to/.test(text)) report.violations.push(text)
})
page.on('pageerror', (error) => report.errors.push(error.message))

const cachedCores = () => page.evaluate(() => new Promise((done) => {
  const open = indexedDB.open('RetroLab-cores')
  open.onerror = () => done({ error: String(open.error) })
  open.onsuccess = () => {
    const db = open.result
    if (!db.objectStoreNames.contains('cores')) { db.close(); done([]); return }
    const all = db.transaction('cores', 'readonly').objectStore('cores').getAll()
    all.onsuccess = () => {
      db.close()
      done(all.result.map((entry) => ({ key: entry.coreId, packageSha256: entry.packageSha256 ?? null, wasmBytes: entry.wasm.byteLength })))
    }
    all.onerror = () => { db.close(); done({ error: String(all.error) }) }
  }
}))

async function playFirstGame(label) {
  // The Play tab, then the first card's play button.
  await page.locator('nav button:has-text("🎮"), button:has-text("🎮")').first().click()
  const play = page.locator('button.action-play, button:has-text("▶")').first()
  await play.waitFor({ state: 'visible', timeout: 30000 })
  await play.click()
  await page.locator('canvas.libretro-canvas').first().waitFor({ state: 'attached', timeout: 60000 })
  await page.waitForTimeout(6000)
  await page.screenshot({ path: resolve(outDir, `${label}.png`) })
}

try {
  const response = await page.goto(base, { waitUntil: 'load' })
  const headers = response.headers()
  report.policy = headers['content-security-policy'] ?? headers['content-security-policy-report-only'] ?? null
  report.policyEnforced = 'content-security-policy' in headers
  report.isolated = await page.evaluate(() => self.crossOriginIsolated)
  await page.waitForTimeout(1500)

  // Add the game: the hub's own file input, as "Add ROMs" does.
  await page.locator('nav button:has-text("🎮"), button:has-text("🎮")').first().click()
  await page.locator('input[type="file"][multiple]').first().setInputFiles(game)
  await playFirstGame('first-launch')
  report.afterFirstLaunch = { coreRequests: [...report.coreRequests], cached: await cachedCores() }

  // Again after a reload: the core comes out of what the browser kept.
  report.coreRequests.length = 0
  await page.reload({ waitUntil: 'load' })
  await page.waitForTimeout(1500)
  await playFirstGame('second-launch')
  report.afterSecondLaunch = { coreRequests: [...report.coreRequests], cached: await cachedCores() }
} catch (error) {
  report.failure = String(error?.stack ?? error)
  await page.screenshot({ path: resolve(outDir, 'failure.png') }).catch(() => {})
} finally {
  writeFileSync(resolve(outDir, 'report.json'), JSON.stringify(report, null, 2))
  await browser.close()
}
console.log(JSON.stringify({
  failure: report.failure ?? null,
  policyEnforced: report.policyEnforced,
  policyNamesEmulatorJs: report.policy ? report.policy.includes('emulatorjs') : null,
  policyNamesOurCdn: report.policy ? report.policy.includes('cores.retrolab.games') : null,
  first: report.afterFirstLaunch,
  second: report.afterSecondLaunch,
  otherCoreHosts: report.otherCoreHosts,
  violations: report.violations.slice(0, 5),
  errors: report.errors.slice(0, 5),
  loaderLines: report.loaderLines,
}, null, 1))
