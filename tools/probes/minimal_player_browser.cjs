#!/usr/bin/env node
// Disposable, muted functional check of the redesigned persistent player.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  if (!process.argv.includes('--run-disposable-browser') || !process.env.NEWSRS_TEST_WEB_ROOT) throw Error('Isolated web build required')
  const root = resolve(__dirname, '../..'), dir = mkdtempSync(join(tmpdir(), 'newsrs-remaining-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'playlist_load_server.py'), '--disposable-test-data', dir])
  const stopped = new Promise(done => server.once('exit', done))
  let browser
  try {
    const fixture = await new Promise((ready, reject) => {
      let text = ''; const timer = setTimeout(() => reject(Error('Fixture timeout')), 60000)
      server.stdout.on('data', data => { text += data; const first = text.split('\n')[0]; if (first.startsWith('{')) { clearTimeout(timer); ready(JSON.parse(first)) } })
      server.stderr.on('data', data => process.stderr.write(data))
      server.once('exit', code => { clearTimeout(timer); reject(Error('Fixture exit ' + code)) })
    })
    browser = await chromium.launch({ headless: true, executablePath: '/usr/bin/google-chrome', args: ['--no-sandbox', '--mute-audio', '--autoplay-policy=no-user-gesture-required'] })
    const page = await browser.newPage({ viewport: { width: 1023, height: 900 } })
    await page.route('**/api/v1/linux-audio-output/playlist/mode', route => route.fulfill({ json: { selected: null } }))
    await page.goto(fixture.url)
    const player = page.locator('.persistent-player')
    await player.getByRole('button', { name: 'Přehrát playlist', exact: true }).click()
    await player.getByRole('button', { name: 'Pozastavit', exact: true }).waitFor()
    await player.locator('.timeline-bars').first().waitFor()
    const slider = player.getByRole('slider', { name: 'Pozice ve skladbě' })
    await slider.focus()
    const before = await page.locator('audio').first().evaluate(audio => audio.currentTime)
    await slider.press('ArrowRight')
    await page.waitForFunction(value => document.querySelector('audio')?.currentTime >= value + 4, before)
    const queueButton = player.getByRole('button', { name: 'Fronta', exact: true })
    await queueButton.click()
    const drawer = page.locator('#queue-drawer')
    const settings = drawer.locator('summary').filter({ hasText: 'Pravidla a přechody přehrávání' })
    await settings.click()
    await drawer.getByLabel('Přechod mezi skladbami').selectOption('medium')
    assert.equal(await drawer.getByLabel('Přechod mezi skladbami').inputValue(), 'medium')
    const repeat = drawer.getByRole('checkbox', { name: 'Opakovat playlist' })
    await repeat.click()
    await page.waitForFunction(() => document.querySelector('.overview-transport button[aria-label="Opakovat playlist"]')?.getAttribute('aria-pressed') === 'true')
    await drawer.getByRole('button', { name: 'Zavřít frontu' }).click()
    await page.waitForFunction(() => document.activeElement?.textContent?.includes('Fronta'))
    for (const width of [320, 390, 1023, 1280]) {
      await page.setViewportSize({ width, height: 900 })
      const geometry = await player.evaluate(element => { const rect = element.getBoundingClientRect(); const seek = element.querySelector('.playback-timeline input').getBoundingClientRect(); return { left: rect.left, right: rect.right, scroll: document.documentElement.scrollWidth, width: document.documentElement.clientWidth, seekWidth: seek.width, seekHeight: seek.height } })
      assert(geometry.left >= -1 && geometry.right <= geometry.width + 1 && geometry.scroll <= geometry.width + 1 && geometry.seekWidth >= 44 && geometry.seekHeight >= 40, JSON.stringify(geometry))
    }
    await page.setViewportSize({ width: 1023, height: 900 })
    await queueButton.click()
    const reopenedSettings = drawer.locator('details.playback-settings')
    if (!(await reopenedSettings.evaluate(element => element.open))) await reopenedSettings.locator('summary').click()
    const released = page.waitForResponse(response => response.url().endsWith('/api/v1/playback/lease/release') && response.ok())
    await drawer.getByRole('button', { name: 'Zastavit', exact: true }).click(); await released
    await player.getByRole('button', { name: 'Přehrát playlist', exact: true }).waitFor()
    console.log(JSON.stringify({ waveform: 'ok', keyboardSeek: 'ok', queueAndFocus: 'ok', transitionAndRepeat: 'ok', stop: 'ok', widths: [320,390,1023,1280] }))
  } finally {
    await browser?.close(); server.kill('SIGTERM'); await stopped; rmSync(dir, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
