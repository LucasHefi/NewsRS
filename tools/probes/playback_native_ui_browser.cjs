#!/usr/bin/env node
// Real UI and local Linux transport against a disposable virtual PipeWire sink.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')
async function main() {
  const i = process.argv.indexOf('--chromium'), chrome = process.argv[i + 1]
  if (!process.argv.includes('--isolated-virtual-sink') || i < 0 || !chrome?.startsWith('/')) throw Error('Isolated virtual sink and Chromium required')
  const root = resolve(__dirname, '../..'), dir = mkdtempSync(join(tmpdir(), 'newsrs-remaining-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'playlist_load_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const config = await new Promise((ok, fail) => {
      let out = ''; const timer = setTimeout(() => fail(Error('Fixture timeout')), 30000)
      server.stdout.on('data', data => { out += data; const line = out.split('\n')[0]; if (line.startsWith('{')) { clearTimeout(timer); ok(JSON.parse(line)) } })
      server.stderr.on('data', data => process.stderr.write(data)); server.on('exit', code => { clearTimeout(timer); fail(Error('Fixture exited ' + code)) })
    })
    browser = await chromium.launch({ headless: true, executablePath: chrome, args: ['--no-sandbox', '--mute-audio'] })
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
    const rules = page.waitForResponse(r => r.url().endsWith('/api/v1/playlist/rules') && r.ok())
    await page.goto(config.url); await rules
    const player = page.locator('.persistent-player')
    await player.getByText('Načítám nebo ukládám pravidla…', { exact: true }).waitFor({ state: 'hidden' })
    assert.equal((await (await page.request.get(config.url + '/api/v1/linux-audio-output/playlist/mode')).json()).selected, 'newsrs_test')
    const starts = []
    page.on('request', request => { if (request.url().endsWith('/linux-audio-output/playlist/start')) starts.push(request.postDataJSON().position) })
    await player.getByRole('button', { name: 'Přehrát playlist', exact: true }).click()
    await player.getByRole('button', { name: 'Pozastavit', exact: true }).waitFor({ timeout: 15000 })
    const slider = player.getByRole('slider', { name: 'Pozice ve skladbě' })
    await player.locator('.timeline-bars').first().waitFor()
    await page.waitForFunction(() => Number(document.querySelector('.persistent-player .playback-timeline input')?.value) > .3)
    const box = await slider.boundingBox()
    const restarted = page.waitForResponse(r => r.url().endsWith('/linux-audio-output/playlist/start') && r.ok())
    await page.mouse.click(box.x + box.width * .6, box.y + box.height / 2)
    await restarted
    await page.waitForFunction(() => { const input = document.querySelector('.persistent-player .playback-timeline input'); return Number(input?.value) > 85 && input?.getAttribute('aria-disabled') !== 'true' }, null, { timeout: 15000 })
    assert.equal(starts.length, 2); assert(starts[1] > 85 && starts[1] < 95)
    await player.getByRole('button', { name: 'Pozastavit', exact: true }).click()
    await player.getByRole('button', { name: 'Přehrát', exact: true }).waitFor()
    await player.getByRole('button', { name: 'Přehrát', exact: true }).click()
    await player.getByRole('button', { name: 'Pozastavit', exact: true }).waitFor({ timeout: 15000 })
    assert.equal(starts.length, 3)
    console.log(JSON.stringify({ remove_sink: true }))
    await player.getByText('Vybraný zvukový výstup byl odpojen', { exact: false }).waitFor({ timeout: 15000 })
    await player.getByRole('button', { name: 'Přehrát', exact: true }).waitFor()
    const released = page.waitForResponse(r => r.url().endsWith('/api/v1/playback/lease/release') && r.ok())
    await player.getByRole('button', { name: 'Zastavit', exact: true }).click(); await released
    console.log(JSON.stringify({ ok: true, native_starts: starts.length, seek_position: starts[1] }))
  } finally {
    if (browser) await browser.close(); server.kill('SIGTERM')
    await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit', done); setTimeout(done, 5000) })
    rmSync(dir, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
