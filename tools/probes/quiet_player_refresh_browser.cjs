#!/usr/bin/env node
// Repeated background reads must not flash the player or discard an activation.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  if (!process.argv.includes('--run-disposable-browser') || !process.env.NEWSRS_TEST_WEB_ROOT) throw Error('Isolated web build required')
  const root = resolve(__dirname, '../..'), directory = mkdtempSync(join(tmpdir(), 'newsrs-remaining-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'playlist_remaining_server.py'), '--disposable-test-data', directory])
  const stopped = new Promise(done => server.once('exit', done))
  let browser, release
  try {
    const fixture = await new Promise((ready, reject) => {
      let text = ''; const timer = setTimeout(() => reject(Error('Fixture timeout')), 60000)
      server.stdout.on('data', data => { text += data; const line = text.split('\n')[0]; if (line.startsWith('{')) { clearTimeout(timer); ready(JSON.parse(line)) } })
      server.stderr.on('data', data => process.stderr.write(data))
      server.once('exit', code => { clearTimeout(timer); reject(Error('Fixture exit ' + code)) })
    })
    browser = await chromium.launch({ headless: true, executablePath: '/usr/bin/google-chrome', args: ['--no-sandbox', '--mute-audio'] })
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
    await page.route('**/api/v1/linux-audio-output/playlist/mode', route => route.fulfill({ json: { selected: null } }))
    const playing = process.argv.includes('--playing')
    let armed = false, heldOnce = false, writes = 0, signalRead
    const polling = new Promise(done => { signalRead = done })
    const held = new Promise(done => { release = done })
    await page.route('**/api/v1/playlist/rules', async route => {
      if (route.request().method() === 'GET' && armed && !heldOnce) { heldOnce = true; signalRead(); await held }
      if (route.request().method() === 'PUT') writes++
      await route.continue().catch(() => {})
    })
    await page.goto(fixture.url)
    const player = page.locator('.persistent-player'), repeat = page.locator('.overview-transport').getByRole('button', { name: 'Opakovat playlist' })
    await page.waitForFunction(() => document.querySelector('.overview-transport button[aria-label="Opakovat playlist"]')?.getAttribute('aria-disabled') === 'false')
    if (playing) {
      await player.getByRole('button', { name: 'Přehrát playlist', exact: true }).click()
      await player.getByRole('button', { name: 'Pozastavit', exact: true }).waitFor()
      await player.locator('.timeline-bars').first().waitFor()
    }
    const before = playing ? await page.locator('audio').first().evaluate(audio => audio.currentTime) : 0
    await page.evaluate(() => {
      window.savedPlayer = document.querySelector('.persistent-player'); window.savedTitle = document.querySelector('#player-title')
      window.playerElementReplacements = 0
      new MutationObserver(records => { for (const record of records) for (const node of [...record.addedNodes, ...record.removedNodes]) if (node.nodeType === Node.ELEMENT_NODE) window.playerElementReplacements++ }).observe(window.savedPlayer, { childList: true, subtree: true })
    })
    armed = true
    await Promise.race([polling, new Promise((_, reject) => setTimeout(() => reject(Error('No periodic rules read')), 15000))])
    assert.equal(await player.getByText('Načítám nebo ukládám pravidla…').count(), 0)
    assert.equal(await repeat.getAttribute('aria-disabled'), 'false')
    assert(await page.evaluate(() => window.savedPlayer === document.querySelector('.persistent-player') && window.savedTitle === document.querySelector('#player-title')))
    assert.equal(await page.evaluate(() => window.playerElementReplacements), 0, 'Polling must not replace player elements')
    if (playing) assert(await page.locator('audio').first().evaluate((audio, time) => !audio.paused && audio.currentTime > time + 5, before))
    await repeat.click()
    assert.equal(writes, 0, 'Write must wait for the read')
    release()
    await page.waitForFunction(() => document.querySelector('.overview-transport button[aria-label="Opakovat playlist"]')?.getAttribute('aria-pressed') === 'true')
    assert.equal(writes, 1, 'Activation during the quiet read must be saved once')
    assert(await page.evaluate(() => window.savedPlayer === document.querySelector('.persistent-player') && window.savedTitle === document.querySelector('#player-title')))
    console.log(JSON.stringify({ playing, periodicRead: 'quiet', playerAndTitle: 'preserved', clickDuringRead: 'saved once' }))
  } finally {
    release?.()
    await browser?.close()
    server.kill('SIGTERM'); await stopped
    rmSync(directory, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
