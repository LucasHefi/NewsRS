#!/usr/bin/env node
// Matching screenshots of two builds against the same disposable tone fixture.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync, mkdirSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')
async function main() {
  const arg = name => { const i = process.argv.indexOf(name); return i < 0 ? undefined : process.argv[i + 1] }
  const chrome = arg('--chromium'), baseline = arg('--baseline-web'), output = arg('--output')
  if (!process.argv.includes('--run-disposable-browser') || !chrome?.startsWith('/') || !baseline?.startsWith('/') || !output?.startsWith('/tmp/')) throw Error('Explicit disposable browser, baseline and temporary output required')
  const root = resolve(__dirname, '../..'); mkdirSync(output, { recursive: true })
  const browser = await chromium.launch({ headless: true, executablePath: chrome, args: ['--no-sandbox', '--mute-audio', '--autoplay-policy=no-user-gesture-required'] })
  try {
    for (const [version, web] of [['baseline', baseline], ['current', arg('--current-web') || join(root, 'frontend/dist')]]) {
      if (process.argv.includes('--current-only') && version === 'baseline') continue
      const dir = mkdtempSync(join(tmpdir(), 'newsrs-remaining-'))
      const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'playlist_load_server.py'), '--disposable-test-data', dir], { env: { ...process.env, NEWSRS_TEST_WEB_ROOT: web } })
      try {
        const config = await new Promise((ok, fail) => {
          let out = ''; const timer = setTimeout(() => fail(Error('Fixture timeout')), 30000)
          server.stdout.on('data', data => { out += data; const line = out.split('\n')[0]; if (line.startsWith('{')) { clearTimeout(timer); ok(JSON.parse(line)) } })
          server.stderr.on('data', data => process.stderr.write(data)); server.on('exit', code => { clearTimeout(timer); fail(Error('Fixture exited ' + code)) })
        })
        for (const width of [320, 390, 1280]) for (const theme of ['dark', 'light']) {
          if (arg('--width') && Number(arg('--width')) !== width) continue
          const page = await browser.newPage({ viewport: { width, height: 900 }, reducedMotion: 'no-preference' })
          await page.addInitScript(value => localStorage.setItem('newsrs-theme', value), theme)
          await page.route('**/api/v1/linux-audio-output/playlist/mode', route => route.fulfill({ json: { selected: null } }))
          const rules = page.waitForResponse(response => response.url().endsWith('/api/v1/playlist/rules') && response.ok())
          await page.goto(config.url); await rules
          const player = page.locator('.persistent-player')
          await player.getByText('Načítám nebo ukládám pravidla…', { exact: true }).waitFor({ state: 'hidden' })
          await player.getByRole('button', { name: 'Přehrát playlist', exact: true }).click()
          try { await player.getByRole('button', { name: 'Pozastavit', exact: true }).waitFor({ timeout: 12000 }) }
          catch (error) { console.error('Player status:', await player.innerText()); throw error }
          await page.locator('audio').first().evaluate(audio => { audio.currentTime = 45 })
          await page.waitForFunction(() => document.querySelector('audio')?.currentTime >= 45)
          if (version === 'current') await player.locator('.timeline-bars').first().waitFor()
          await player.getByRole('button', { name: 'Pozastavit', exact: true }).click()
          await player.getByRole('button', { name: 'Přehrát', exact: true }).waitFor()
          await page.waitForTimeout(250)
          const geometry = await player.evaluate(element => ({ left: element.getBoundingClientRect().left, right: element.getBoundingClientRect().right, viewport: document.documentElement.clientWidth, scroll: document.documentElement.scrollWidth }))
          assert(geometry.left >= -1 && geometry.right <= geometry.viewport + 1 && geometry.scroll <= geometry.viewport + 1, JSON.stringify(geometry))
          if (version === 'current') {
            const newSong = page.getByRole('button', { name: 'Nová skladba', exact: true })
            const box = await newSong.boundingBox()
            assert(box && box.x >= 0 && box.x + box.width <= width && (width > 400 || (box.width >= 44 && box.height >= 44)), `Top action clipped at ${width}: ${JSON.stringify(box)}`)
          }
          await page.screenshot({ path: join(output, `${version}-${theme}-${width}.png`), animations: 'disabled' })
          if (version === 'current' && width <= 400) {
            const newSong = page.getByRole('button', { name: 'Nová skladba', exact: true })
            await newSong.click()
            await page.getByRole('dialog').waitFor()
            await page.getByRole('button', { name: 'Zavřít průvodce' }).click()
            await page.getByRole('dialog').waitFor({ state: 'hidden' })
          }
          const released = page.waitForResponse(response => response.url().endsWith('/api/v1/playback/lease/release') && response.ok())
          const stop = player.getByRole('button', { name: 'Zastavit', exact: true })
          if (await stop.count()) await stop.click()
          else {
            await player.getByRole('button', { name: 'Fronta', exact: true }).click()
            const drawer = page.locator('#queue-drawer')
            await drawer.getByText('Pravidla a přechody přehrávání', { exact: false }).click()
            await drawer.getByRole('button', { name: 'Zastavit', exact: true }).click()
          }
          await released
          await page.close()
          console.log(`${version} ${theme} ${width}: screenshot and horizontal layout passed`)
        }
      } finally {
        server.kill('SIGTERM'); await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit', done); setTimeout(done, 5000) })
        rmSync(dir, { recursive: true, force: true })
      }
    }
  } finally { await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
