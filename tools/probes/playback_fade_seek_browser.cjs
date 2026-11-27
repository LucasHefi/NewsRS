#!/usr/bin/env node
// Exercises real HTML audio controls against an isolated silent playlist.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const index = process.argv.indexOf('--chromium'), chrome = process.argv[index + 1]
  if (!process.argv.includes('--run-disposable-browser') || index < 0 || !chrome?.startsWith('/')) throw Error('Disposable browser and absolute Chromium required')
  const root = resolve(__dirname, '../..'), dir = mkdtempSync(join(tmpdir(), 'newsrs-remaining-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'playlist_remaining_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const config = await new Promise((ok, fail) => {
      let out = ''; const timer = setTimeout(() => fail(Error('Fixture timeout')), 30000)
      server.stdout.on('data', data => { out += data; const line = out.split('\n')[0]; if (line.startsWith('{')) { clearTimeout(timer); ok(JSON.parse(line)) } })
      server.stderr.on('data', data => process.stderr.write(data)); server.on('exit', code => { clearTimeout(timer); fail(Error('Fixture exited ' + code)) })
    })
    browser = await chromium.launch({ headless: true, executablePath: chrome, args: ['--no-sandbox', '--mute-audio', '--autoplay-policy=no-user-gesture-required'] })
    for (const [mode, seconds] of [['short', 2], ['medium', 4], ['long', 8]]) {
    const page = await browser.newPage()
    await page.addInitScript(value => localStorage.setItem('newsrs-playlist-transition-v1', value), mode)
    await page.route('**/api/v1/linux-audio-output/playlist/mode', route => route.fulfill({ json: { selected: null } }))
    const rules = page.waitForResponse(response => response.url().endsWith('/api/v1/playlist/rules') && response.ok())
    await page.goto(config.url); await rules
    const player = page.locator('.persistent-player'), audio = page.locator('audio').first()
    await player.getByText('Načítám nebo ukládám pravidla…', { exact: true }).waitFor({ state: 'hidden' })
    await player.getByRole('button', { name: 'Přehrát playlist', exact: true }).click()
    await player.getByRole('button', { name: 'Pozastavit', exact: true }).waitFor()
    const slider = player.getByRole('slider', { name: 'Pozice ve skladbě' })
    await page.waitForTimeout(350)
    const initialVolume = await audio.evaluate(element => element.volume)
    assert(initialVolume > 0 && initialVolume < .7, `${mode}: fade-in should be in progress, got ${initialVolume}`)
    await page.waitForFunction(() => document.querySelector('audio')?.volume > .95, null, { timeout: (seconds + 3) * 1000 })
    // Use a real pointer gesture through the visible timeline.
    const box = await slider.boundingBox()
    await page.mouse.click(box.x + box.width * .925, box.y + box.height / 2)
    await page.waitForFunction(() => { const a = document.querySelector('audio'); return a && a.currentTime >= 18 && a.volume < .85 }, null, { timeout: 3000 })
    await page.mouse.click(box.x + box.width * .25, box.y + box.height / 2)
    await page.waitForFunction(() => { const a = document.querySelector('audio'); return a && a.currentTime < 7 && a.volume > .95 }, null, { timeout: 3000 })
    await page.waitForTimeout(700)
    assert((await audio.evaluate(element => element.volume)) > .95, 'Backward seek must cancel the ending fade')
    const released = page.waitForResponse(response => response.url().endsWith('/api/v1/playback/lease/release') && response.ok())
    await player.getByRole('button', { name: 'Zastavit', exact: true }).click(); await released
    await page.close()
    console.log(`${seconds}s: fade-in and ending fade observed; backward seek restores volume.`)
    }
  } finally {
    if (browser) await browser.close(); server.kill('SIGTERM')
    await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit', done); setTimeout(done, 5000) })
    rmSync(dir, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
