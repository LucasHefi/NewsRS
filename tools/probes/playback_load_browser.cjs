#!/usr/bin/env node
// Disposable muted playback; reports monotonic samples for correlation with OBS.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const mono = () => Number(process.hrtime.bigint()) / 1e9
async function main() {
  const i = process.argv.indexOf('--chromium'), chrome = process.argv[i + 1]
  if (!process.argv.includes('--run-disposable-browser') || i < 0 || !chrome?.startsWith('/')) throw Error('Disposable browser and Chromium required')
  const root = resolve(__dirname, '../..'), dir = mkdtempSync(join(tmpdir(), 'newsrs-remaining-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'playlist_load_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const config = await new Promise((ok, fail) => {
      let output = ''; const timer = setTimeout(() => fail(Error('Fixture timeout')), 30000)
      server.stdout.on('data', data => { output += data; const line = output.split('\n')[0]; if (line.startsWith('{')) { clearTimeout(timer); ok(JSON.parse(line)) } })
      server.stderr.on('data', data => process.stderr.write(data)); server.on('exit', code => { clearTimeout(timer); fail(Error('Fixture exited ' + code)) })
    })
    browser = await chromium.launch({ headless: true, executablePath: chrome, args: ['--no-sandbox', '--mute-audio', '--autoplay-policy=no-user-gesture-required'] })
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, reducedMotion: 'no-preference' })
    await page.route('**/api/v1/linux-audio-output/playlist/mode', route => route.fulfill({ json: { selected: null } }))
    const rules = page.waitForResponse(response => response.url().endsWith('/api/v1/playlist/rules') && response.ok())
    await page.goto(config.url); await rules
    const player = page.locator('.persistent-player')
    await player.getByText('Načítám nebo ukládám pravidla…', { exact: true }).waitFor({ state: 'hidden' })
    await player.getByRole('button', { name: 'Přehrát playlist', exact: true }).click()
    await player.getByRole('button', { name: 'Pozastavit', exact: true }).waitFor()
    await player.locator('summary').click()
    const cdp = await page.context().newCDPSession(page); await cdp.send('Performance.enable')
    let stop = false, enabled = false
    process.stdin.on('data', () => { stop = true }); process.stdin.resume()
    console.log(JSON.stringify({ ready: true, monotonic: mono() }))
    const started = mono(), samples = []
    while (!stop && mono() - started < 130) {
      const metrics = Object.fromEntries((await cdp.send('Performance.getMetrics')).metrics.map(item => [item.name, item.value]))
      const audio = await page.locator('audio').first().evaluate(a => ({ time: a.currentTime, paused: a.paused, ready: a.readyState }))
      samples.push({ monotonic: mono(), ...audio, enabled, task: metrics.TaskDuration, script: metrics.ScriptDuration })
      if (samples.length % 2 === 0) {
        await player.getByRole('button', { name: enabled ? 'Živé spektrum zapnuto' : 'Živé spektrum vypnuto' }).click()
        enabled = !enabled
      }
      await page.waitForTimeout(1000)
    }
    console.log(JSON.stringify({ samples }))
  } finally {
    if (browser) await browser.close(); server.kill('SIGTERM')
    await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit', done); setTimeout(done, 5000) })
    rmSync(dir, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
