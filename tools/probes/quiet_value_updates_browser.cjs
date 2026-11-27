#!/usr/bin/env node
// Only changed values animate; repeated identical data keeps the same nodes.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  if (!process.argv.includes('--run-disposable-browser') || !process.env.NEWSRS_TEST_WEB_ROOT) throw Error('Isolated web build required')
  const root = resolve(__dirname, '../..'), dir = mkdtempSync(join(tmpdir(), 'newsrs-remaining-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'playlist_remaining_server.py'), '--disposable-test-data', dir])
  const stopped = new Promise(done => server.once('exit', done))
  let browser
  try {
    const fixture = await new Promise((ready, reject) => {
      let text = ''; const timer = setTimeout(() => reject(Error('Fixture timeout')), 60000)
      server.stdout.on('data', data => { text += data; const first = text.split('\n')[0]; if (first.startsWith('{')) { clearTimeout(timer); ready(JSON.parse(first)) } })
      server.stderr.on('data', data => process.stderr.write(data))
      server.once('exit', code => { clearTimeout(timer); reject(Error('Fixture exit ' + code)) })
    })
    browser = await chromium.launch({ headless: true, executablePath: '/usr/bin/google-chrome', args: ['--no-sandbox', '--mute-audio'] })
    await Promise.all(['no-preference', 'reduce'].map(async motion => {
      const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, reducedMotion: motion })
      await page.addInitScript(() => {
        window.valueAnimations = 0
        const animate = Element.prototype.animate
        Element.prototype.animate = function (...args) {
          if (this.classList.contains('updated-value')) window.valueAnimations++
          return animate.apply(this, args)
        }
      })
      let playlistCount = 2, reads = 0
      await page.route('**/api/v1/workflow/status', route => { reads++; return route.fulfill({ json: { selected_articles: 0, approved_lyrics: 1, lyric_documents: 1, track_records: 4, playlist_entries: playlistCount } }) })
      await page.goto(fixture.url)
      await page.getByText('Podrobnosti studia a statistiky', { exact: true }).click()
      const count = page.locator('.overview-counts').first().locator('.updated-value')
      await count.waitFor(); assert.equal(await count.textContent(), '2')
      await count.evaluate(node => { window.savedValue = node; window.savedPanel = node.closest('.panel') })
      await page.waitForFunction(() => document.querySelector('.overview-counts .updated-value')?.textContent === '2')
      await new Promise((resolveWait, reject) => { const timer = setInterval(() => { if (reads >= 2) { clearInterval(timer); resolveWait() } }, 100); setTimeout(() => { clearInterval(timer); reject(Error('No repeated read')) }, 9000).unref() })
      assert.equal(await page.evaluate(() => window.valueAnimations), 0, 'Identical readings must not animate')
      playlistCount = 3
      await page.waitForFunction(() => document.querySelector('.overview-counts .updated-value')?.textContent === '3', null, { timeout: 9000 })
      assert(await page.evaluate(() => window.savedValue === document.querySelector('.overview-counts .updated-value') && window.savedPanel === document.querySelector('.overview-counts .updated-value').closest('.panel')))
      assert.equal(await page.evaluate(() => window.valueAnimations), motion === 'reduce' ? 0 : 1)
      await page.close()
    }))
    console.log(JSON.stringify({ sameData: 'no animation', changedValue: 'animated alone', reducedMotion: 'respected', nodes: 'preserved' }))
  } finally {
    await browser?.close(); server.kill('SIGTERM'); await stopped; rmSync(dir, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
