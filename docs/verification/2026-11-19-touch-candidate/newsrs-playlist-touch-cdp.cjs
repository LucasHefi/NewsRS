const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { resolve, join } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const root = mkdtempSync(join(tmpdir(), 'newsrs-remaining-'))
  const server = spawn(resolve('.venv/bin/python'), [
    resolve('tools/probes/playlist_remaining_server.py'), '--disposable-test-data', root,
  ])
  let browser
  try {
    const { url } = await new Promise((done, fail) => {
      const timer = setTimeout(() => fail(Error('Fixture timeout')), 20000)
      let output = ''
      server.stdout.on('data', data => {
        output += data
        if (output.includes('\n')) {
          clearTimeout(timer)
          done(JSON.parse(output.split('\n')[0]))
        }
      })
      server.stderr.on('data', data => process.stderr.write(data))
    })
    browser = await chromium.launch({ executablePath: '/usr/bin/google-chrome', args: ['--no-sandbox', '--mute-audio'] })
    const width = Number(process.env.NEWSRS_TOUCH_WIDTH ?? 390)
    assert([320, 390].includes(width))
    const page = await browser.newPage({ viewport: { width, height: 900 }, isMobile: true, hasTouch: true })
    const cdp = await page.context().newCDPSession(page)
    const touch = (type, touchPoints) => cdp.send('Input.dispatchTouchEvent', { type, touchPoints })
    await page.addInitScript(() => {
      window.pointerTrace = []
      for (const event of ['pointerdown','pointermove','pointercancel','pointerup']) {
        document.addEventListener(event, e => window.pointerTrace.push({
          event, x:e.clientX, y:e.clientY, id:e.pointerId, primary:e.isPrimary,
          at:document.elementFromPoint(e.clientX,e.clientY)?.closest('[data-playlist-entry]')?.getAttribute('value')
        }),true)
      }
    })
    const playlist = async () => (await page.request.get(url + '/api/v1/playlist')).json()
    const state = await playlist()
    const [a, b, c] = state.entries.map(entry => entry.id)
    assert.ok(a && b && c)
    let writes = 0
    page.on('request', request => {
      if (request.method() === 'PUT' && request.url().endsWith('/api/v1/playlist/order')) writes++
    })
    await page.goto(url)
    await page.locator('.nav-item').filter({ hasText: /^Playlist$/ }).click()
    const row = id => page.locator(`[data-playlist-entry="${id}"]`)
    const grip = row(a).getByRole('button', { name: /^Přesunout/ })
    await grip.waitFor()
    await grip.evaluate(button => button.scrollIntoView({ block: 'center' }))
    const bounds = await grip.boundingBox()
    const target = await row(b).boundingBox()
    assert(bounds && target)
    const point = { id: 0, x: Math.round(bounds.x + bounds.width / 2), y: Math.round(bounds.y + bounds.height / 2) }
    const end = { ...point, y: Math.round(target.y + 30) }
    assert(end.y > 0 && end.y < 780)
    await touch('touchStart', [point])
    await touch('touchStart', [point, { ...end, id: 1 }])
    await touch('touchMove', [point, { ...end, id: 1, y: end.y + 12 }])
    assert.notEqual(await row(b).getAttribute('data-drop'), 'true')
    await touch('touchCancel', [])
    assert.equal(writes, 0)
    assert.deepEqual((await playlist()).entries.map(entry => entry.id), [a, b, c])
    await touch('touchStart', [point])
    await touch('touchMove', [end])
    await page.waitForFunction(id => document.querySelector(`[data-playlist-entry="${id}"]`)?.dataset.drop === 'true', b)
    await page.waitForFunction(() => {
      const badge = document.querySelector('.queue-drag-status')
      const rect = badge.getBoundingClientRect()
      return rect.left >= 0 && rect.right <= innerWidth && getComputedStyle(badge).pointerEvents === 'none'
    })
    if (process.env.NEWSRS_TOUCH_SCREENSHOT) {
      await page.screenshot({ path: process.env.NEWSRS_TOUCH_SCREENSHOT, animations: 'disabled' })
    }
    await touch('touchEnd', [])
    try { await page.getByRole('status').filter({ hasText: 'přesunuta na pozici 2' }).waitFor({timeout:6000}) }
    catch (error) {
      console.error(JSON.stringify({writes,trace:await page.evaluate(()=>window.pointerTrace),status:await page.locator('[data-queue-order] [role=status]').allTextContents(),alerts:await page.locator('[data-queue-order] [role=alert]').allTextContents()}))
      throw error
    }
    assert.equal(writes, 1)
    assert.deepEqual((await playlist()).entries.map(entry => entry.id), [b, a, c])
    console.log(JSON.stringify({ ok: true, browser_touch_emulation: true, viewport: width, secondary_touch_ignored: true,
      cancel_preserved_order: true, primary_touch_placed_expected_order: true, physical_touch_tested: false }))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM')
    await new Promise(done => {
      if (server.exitCode !== null) return done()
      server.once('exit', done)
      setTimeout(done, 2000).unref()
    })
    rmSync(root, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
