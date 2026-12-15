// Drives the lab page as a person would: choose a core, choose a game file,
// press play, and read the page's numbers.
//
// usage: node pick_game.mjs <page url> <core id> <game file> <seconds> <output png> [--today] [--bios <file>]...
//
// Run it from a folder where the `playwright` package resolves.
import { createRequire } from 'node:module'
import { resolve } from 'node:path'
const [url, coreId, game, seconds, png, ...flags] = process.argv.slice(2)
const biosFiles = flags.flatMap((flag, i) => (flag === '--bios' ? [flags[i + 1]] : []))
const require = createRequire(resolve(process.cwd(), 'package.json'))
const { chromium } = require('playwright')
const browser = await chromium.launch({ headless: true, args: ['--autoplay-policy=no-user-gesture-required'] })
const page = await browser.newPage({ viewport: { width: 1400, height: 900 } })
const lines = []
page.on('console', (m) => { if (/\[lab\]|error/i.test(m.text())) lines.push(m.text().slice(0, 300)) })
page.on('pageerror', (e) => lines.push(`pageerror: ${e.message}`))
await page.goto(url, { waitUntil: 'load' })
await page.waitForFunction(() => !!window.__lab)
await page.selectOption('#core', coreId)
const started = Date.now()
await page.setInputFiles('#game', game)
await page.waitForFunction(() => !/reading|no game chosen|choose a game/.test(document.getElementById('chosen').textContent), null, { timeout: 180000 })
const chosen = await page.textContent('#chosen')
const readMs = Date.now() - started
if (biosFiles.length) {
  await page.setInputFiles('#bios', biosFiles)
  await page.waitForTimeout(1500)
}
await page.click('#hosted-go')
await page.waitForFunction(() => /frames\/s/.test(document.getElementById('stats').textContent), null, { timeout: 180000 })
if (flags.includes('--today')) await page.click('#today-go')
await page.waitForTimeout(Number(seconds) * 1000)
const stats = await page.textContent('#stats')
const report = await page.evaluate(() => window.__lab.hostedReport())
const picture = await page.evaluate(() => {
  const p = window.__lab.hostedPicture()
  let lit = 0
  for (let i = 0; i < p.rgba.length; i += 4) if (p.rgba[i] + p.rgba[i + 1] + p.rgba[i + 2] > 24) lit++
  return { width: p.width, height: p.height, litShare: lit / (p.rgba.length / 4) }
})
const today = flags.includes('--today') ? await page.evaluate(() => window.__lab.todayReport()) : null
await page.screenshot({ path: png })
await browser.close()
console.log(JSON.stringify({ chosen, readMs, stats, frames: report.frames, frameMs: report.frameMs, presentMs: report.presentMs, dropped: report.dropped, memoryMB: Math.round(report.memoryBytes / 1048576), audio: report.audioHealth, picture, today: today && { frameCount: today.frameCount, memoryMB: Math.round(today.memoryBytes / 1048576) }, lines: lines.slice(0, 12) }, null, 1))
