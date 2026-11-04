#!/usr/bin/env node
// Verify the first action against an actual empty disposable database.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')
async function main() {
  const arg = name => { const index = process.argv.indexOf(name); return index < 0 ? null : process.argv[index + 1] }
  const chrome = arg('--chromium'), screenshot = arg('--screenshot')
  if (!process.argv.includes('--run-disposable-browser') || !chrome?.startsWith('/')) throw Error('Explicit disposable browser and Chromium required')
  if (screenshot && !/^\/tmp\/newsrs-overview-empty-[a-z0-9-]+\.png$/.test(screenshot)) throw Error('Invalid screenshot path')
  const root = resolve(__dirname, '../..'), dir = mkdtempSync(join(tmpdir(), 'newsrs-overview-empty-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'overview_empty_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const { url } = await new Promise((ok, bad) => {
      let output = ''; const timer = setTimeout(() => bad(Error('Server timeout')), 60000)
      server.stdout.on('data', data => { output += data; const line = output.split('\n')[0]; if (line.startsWith('{')) { clearTimeout(timer); ok(JSON.parse(line)) } })
      server.stderr.on('data', data => process.stderr.write(data)); server.on('exit', code => { clearTimeout(timer); bad(Error('Server exited ' + code)) })
    })
    browser = await chromium.launch({ headless: true, executablePath: chrome, args: ['--no-sandbox', '--mute-audio'] })
    const page = await browser.newPage({ viewport: { width: 1920, height: 1080 } })
    await page.route('**/api/v1/system/metrics', route => route.fulfill({ status: 503, json: { detail: 'synthetic' } }))
    await page.route('**/api/v1/alerts', route => route.fulfill({ status: 503, json: { detail: 'synthetic' } }))
    await page.goto(url)
    const status = await (await page.request.get(url + '/api/v1/workflow/status')).json()
    assert.deepEqual(status, { selected_articles: 0, approved_lyrics: 0, lyric_documents: 0, track_records: 0, playlist_entries: 0 })
    const workflow = page.locator('section').filter({ has: page.getByRole('heading', { name: 'Průběh tvorby' }) })
    await workflow.getByText('Začněte výběrem zprávy.', { exact: false }).waitFor()
    assert.equal(await workflow.locator('.stage-first').count(), 1)
    assert.equal(await workflow.locator('.stage-first button').innerText(), 'Vybrat zprávy')
    if (screenshot) await page.screenshot({ path: screenshot, fullPage: true })
    await page.setViewportSize({ width: 390, height: 844 })
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
    assert.equal(await workflow.getByRole('button', { name: 'Vybrat zprávy' }).isVisible(), true)
    await workflow.getByRole('button', { name: 'Vybrat zprávy' }).click()
    await page.getByRole('heading', { name: 'Zprávy', level: 1 }).waitFor()
    console.log(JSON.stringify({ ok: true, actual_empty_database: true, empty_recommendation: true, news_navigation: true,
      no_horizontal_overflow_390: true, metrics_and_alerts_simulated_unavailable: true, packaged_backend_and_ui: !!process.env.NEWSRS_TEST_BACKEND_ROOT }))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM')
    await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit', done); setTimeout(done, 5000) })
    rmSync(dir, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
