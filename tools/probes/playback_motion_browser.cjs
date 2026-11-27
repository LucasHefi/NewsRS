#!/usr/bin/env node
// Checks the real UI against a disposable synthetic playlist and silent WAV.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function stopPlayback(page, player) {
  const released = page.waitForResponse(response => response.url().endsWith('/api/v1/playback/lease/release') && response.ok())
  await player.getByRole('button', { name: 'Zastavit', exact: true }).click()
  await released
}

async function main() {
  const index = process.argv.indexOf('--chromium')
  const chrome = process.argv[index + 1]
  if (!process.argv.includes('--run-disposable-browser') || index < 0 || !chrome?.startsWith('/')) throw Error('Expected disposable browser and absolute Chromium path')
  const root = resolve(__dirname, '../..')
  const directory = mkdtempSync(join(tmpdir(), 'newsrs-remaining-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'playlist_remaining_server.py'), '--disposable-test-data', directory])
  let browser
  try {
    const config = await new Promise((resolveConfig, reject) => {
      let output = ''
      const timer = setTimeout(() => reject(Error('Fixture timed out')), 60000)
      server.stdout.on('data', data => {
        output += data
        const line = output.split('\n')[0]
        if (line.startsWith('{')) { clearTimeout(timer); resolveConfig(JSON.parse(line)) }
      })
      server.stderr.on('data', data => process.stderr.write(data))
      server.on('exit', code => { clearTimeout(timer); reject(Error(`Fixture exited ${code}`)) })
    })
    browser = await chromium.launch({ headless: true, executablePath: chrome, args: ['--no-sandbox', '--mute-audio', '--force-renderer-accessibility', '--autoplay-policy=no-user-gesture-required'] })
    for (const reducedMotion of ['no-preference', 'reduce']) {
      const page = await browser.newPage({ viewport: { width: 390, height: 900 }, reducedMotion })
      await page.addInitScript(() => {
        window.playlistAnimations = 0
        window.pageAnimations = 0
        const original = Element.prototype.animate
        Element.prototype.animate = function (...args) {
          if (this.hasAttribute('data-playlist-entry')) window.playlistAnimations++
          if (this.parentElement?.id === 'main') window.pageAnimations++
          return original.apply(this, args)
        }
      })
      await page.route('**/api/v1/linux-audio-output/playlist/mode', route => route.fulfill({ json: { selected: null } }))
      if (reducedMotion === 'reduce') await page.route('**/api/v1/playlist/entries/*/envelope', route => route.fulfill({ status: 503, json: { detail: 'Test unavailable' } }))
      const rulesReady = page.waitForResponse(response => response.url().endsWith('/api/v1/playlist/rules') && response.ok())
      await page.goto(config.url)
      await rulesReady
      const player = page.locator('.persistent-player')
      await player.getByRole('button', { name: 'Přehrát playlist', exact: true }).click()
      await player.getByRole('button', { name: 'Pozastavit', exact: true }).waitFor()
      const timeline = player.locator('.playback-timeline')
      const slider = timeline.getByRole('slider')
      await page.waitForFunction(() => !document.querySelector('.persistent-player .playback-timeline input')?.disabled)
      if (reducedMotion === 'no-preference') {
        const bars = timeline.locator('.timeline-bars').first()
        await bars.waitFor()
        const playedBefore = await timeline.locator('.timeline-track').evaluate(element => parseFloat(element.style.getPropertyValue('--played')))
        await page.waitForFunction(previous => parseFloat(document.querySelector('.persistent-player .timeline-track')?.style.getPropertyValue('--played') || '0') > previous, playedBefore, { timeout: 3000 })
        await page.waitForFunction(() => {
          const track = document.querySelector('.persistent-player .timeline-track')
          const bars = track?.querySelector('.timeline-bars')
          const expected = Math.max(8, Math.min(64, Math.floor(track.getBoundingClientRect().width / 3)))
          return bars?.children.length === expected
        })
        const narrowCount = await bars.locator('span').count()
        await page.setViewportSize({ width: 1280, height: 900 })
        await page.waitForFunction(count => document.querySelectorAll('.persistent-player .timeline-bars:not(.timeline-bars-played) > span').length > count, narrowCount)
        await page.setViewportSize({ width: 390, height: 900 })
        await page.waitForFunction(count => document.querySelectorAll('.persistent-player .timeline-bars:not(.timeline-bars-played) > span').length === count, narrowCount)
      }
      else assert.equal(await timeline.locator('.timeline-bars').count(), 0)
      const box = await slider.boundingBox()
      await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2)
      await page.waitForFunction(() => Number(document.querySelector('.persistent-player .playback-timeline input')?.value) > 7)
      await slider.focus()
      await page.waitForTimeout(1500)
      const before = await page.locator('audio').first().evaluate(audio => audio.currentTime)
      await slider.press('ArrowRight')
      await page.waitForFunction(value => document.querySelector('audio')?.currentTime >= value + 4.5, before)
      const accessibility = await page.context().newCDPSession(page)
      await accessibility.send('Accessibility.enable')
      const tree = await accessibility.send('Accessibility.getFullAXTree')
      const accessibleSlider = tree.nodes.find(node => node.role?.value === 'slider' && node.name?.value === 'Pozice ve skladbě')
      assert(accessibleSlider, 'Timeline must expose a named slider')
      assert(/ z 0:20/.test(accessibleSlider.description?.value ?? ''), 'Slider must expose its position and duration')
      await accessibility.detach()

      await player.locator('summary').click()
      const spectrum = player.getByRole('button', { name: 'Živé spektrum vypnuto' })
      assert.equal(await spectrum.getAttribute('aria-pressed'), 'false')
      await spectrum.click()
      if (reducedMotion === 'reduce') await player.getByText('Vypnuto systémovým omezením pohybu.').waitFor()
      else {
        await player.locator('.spectrum-bars > span').first().waitFor()
        assert.equal(await player.locator('.spectrum-bars > span').count(), 12)
      }
      await stopPlayback(page, player)
      await player.getByRole('button', { name: 'Fronta', exact: true }).click()
      const drawer = page.locator('#queue-drawer')
      const close = drawer.getByRole('button', { name: 'Zavřít frontu' })
      await close.waitFor()
      assert(await close.evaluate(element => element === document.activeElement))
      const rows = drawer.locator('[data-playlist-entry]')
      await rows.first().waitFor()
      const firstId = await rows.first().getAttribute('data-playlist-entry')
      const grip = rows.first().locator('.queue-grip')
      await grip.focus()
      await grip.press('ArrowDown')
      await page.waitForFunction(id => document.querySelectorAll('#queue-drawer [data-playlist-entry]')[1]?.getAttribute('data-playlist-entry') === id, firstId)
      await page.waitForTimeout(400)
      assert(await rows.nth(1).locator('.queue-grip').evaluate(element => element === document.activeElement))
      const animations = await page.evaluate(() => window.playlistAnimations)
      assert(reducedMotion === 'reduce' ? animations === 0 : animations > 0)
      const movedGrip = rows.nth(1).locator('.queue-grip')
      await movedGrip.press('ArrowUp')
      await page.waitForFunction(id => document.querySelector('#queue-drawer [data-playlist-entry]')?.getAttribute('data-playlist-entry') === id, firstId)
      await page.waitForTimeout(300)
      let releaseRefresh, holdRefresh = true, orderWrites = 0
      page.on('request', request => { if (request.method() === 'PUT' && request.url().endsWith('/api/v1/playlist/order')) orderWrites++ })
      await page.route('**/api/v1/playlist', async route => {
        const result = await route.fetch(), data = await result.json()
        if (holdRefresh) await new Promise(resolve => { releaseRefresh = resolve })
        data.revision++
        data.entries[0].title = 'Změněná testovací skladba'
        data.entries.push({ ...data.entries[0], id: '21234567-89ab-cdef-0123-456789abcdef', artifact_id: '31234567-89ab-cdef-0123-456789abcdef', title: 'Nová testovací skladba' })
        await route.fulfill({ json: data })
      })
      const changedFocus = rows.first().locator('.queue-grip')
      await changedFocus.focus()
      const beforeChange = await page.evaluate(() => window.playlistAnimations)
      const lockedGrip = await changedFocus.boundingBox()
      const otherRow = await rows.nth(1).boundingBox()
      await page.mouse.move(lockedGrip.x + lockedGrip.width / 2, lockedGrip.y + lockedGrip.height / 2)
      await page.mouse.down()
      await drawer.locator('[data-playlist-refresh]').evaluate(element => element.click())
      await page.waitForFunction(() => document.querySelector('#queue-drawer .queue-grip')?.getAttribute('aria-disabled') === 'true')
      await page.mouse.move(otherRow.x + otherRow.width / 2, otherRow.y + otherRow.height / 2); await page.mouse.up()
      await changedFocus.press('ArrowDown')
      await page.mouse.move(lockedGrip.x + lockedGrip.width / 2, lockedGrip.y + lockedGrip.height / 2)
      await page.mouse.down(); await page.mouse.move(otherRow.x + otherRow.width / 2, otherRow.y + otherRow.height / 2); await page.mouse.up()
      assert.equal(orderWrites, 0, 'A pending refresh must block keyboard and pointer reorder')
      assert(await changedFocus.evaluate(element => element === document.activeElement), 'Pending refresh keeps the grip focused')
      for (let i = 0; !releaseRefresh && i < 100; i++) await new Promise(resolve => setTimeout(resolve, 20))
      holdRefresh = false; assert(releaseRefresh); releaseRefresh()
      await drawer.getByText('Nová testovací skladba', { exact: true }).waitFor()
      await drawer.getByText('Změněná testovací skladba', { exact: true }).waitFor()
      const afterChange = await page.evaluate(() => window.playlistAnimations)
      assert.equal(afterChange - beforeChange, reducedMotion === 'reduce' ? 0 : 2, 'Only the added and changed rows should be highlighted')
      assert(await changedFocus.evaluate(element => element === document.activeElement), 'The changed row retains focus')
      await drawer.locator('[data-playlist-refresh]').evaluate(element => element.click())
      await page.waitForTimeout(500)
      assert.equal(await page.evaluate(() => window.playlistAnimations), afterChange, 'Identical refresh must not replay row animations')
      await page.unroute('**/api/v1/playlist')
      await page.keyboard.press('Escape')
      const queueButton = player.getByRole('button', { name: 'Fronta', exact: true })
      assert(await queueButton.evaluate(element => element === document.activeElement))
      await page.waitForTimeout(250)
      assert.equal(await drawer.count(), 0)
      await page.evaluate(() => { window.pageAnimations = 0 })
      await page.getByRole('button', { name: 'Zprávy', exact: true }).first().click()
      await page.locator('.source-panel-root:not([hidden])').waitFor()
      if (reducedMotion === 'no-preference') await page.waitForFunction(() => window.pageAnimations > 0)
      else { await page.waitForTimeout(200); assert.equal(await page.evaluate(() => window.pageAnimations), 0) }
      await page.close()
      console.log(`${reducedMotion}: timeline, spectrum and queue passed`)
    }
    for (const width of [320, 390]) {
      const page = await browser.newPage({ viewport: { width, height: 900 }, isMobile: true, hasTouch: true })
      await page.route('**/api/v1/linux-audio-output/playlist/mode', route => route.fulfill({ json: { selected: null } }))
      await page.goto(config.url)
      const player = page.locator('.persistent-player')
      await player.getByRole('button', { name: 'Přehrát playlist', exact: true }).click()
      await player.getByRole('button', { name: 'Pozastavit', exact: true }).waitFor()
      const slider = player.locator('.playback-timeline input')
      await page.waitForFunction(() => !document.querySelector('.persistent-player .playback-timeline input')?.disabled)
      const bars = player.locator('.timeline-bars').first()
      await bars.waitFor()
      await page.waitForFunction(() => {
        const container = document.querySelector('.persistent-player .timeline-bars')
        const last = container?.lastElementChild
        return !!last && Math.abs(last.getBoundingClientRect().right - container.getBoundingClientRect().right) < 2
      })
      const bounds = await slider.boundingBox()
      const cdp = await page.context().newCDPSession(page)
      const point = fraction => ({ id: 0, x: Math.round(bounds.x + bounds.width * fraction), y: Math.round(bounds.y + bounds.height / 2) })
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [point(.25)] })
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [point(.75)] })
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
      await page.waitForFunction(() => Number(document.querySelector('.persistent-player .playback-timeline input')?.value) > 12)
      await stopPlayback(page, player)
      await page.close()
      console.log(`${width}px: emulated touch seek passed`)
    }
    for (const theme of ['dark', 'light']) {
      const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
      await page.addInitScript(value => localStorage.setItem('newsrs-theme', value), theme)
      await page.route('**/api/v1/linux-audio-output/playlist/mode', route => route.fulfill({ json: { selected: null } }))
      const rulesReady = page.waitForResponse(response => response.url().endsWith('/api/v1/playlist/rules') && response.ok())
      await page.goto(config.url); await rulesReady
      await page.evaluate(() => { document.documentElement.style.zoom = '200%' })
      assert.equal(await page.locator('html').getAttribute('data-theme'), theme)
      const player = page.locator('.persistent-player')
      await player.getByRole('button', { name: 'Přehrát playlist', exact: true }).click()
      await player.getByRole('button', { name: 'Pozastavit', exact: true }).waitFor()
      await player.locator('.timeline-bars').first().waitFor()
      const contrast = await player.evaluate(element => {
        const rgb = node => getComputedStyle(node).backgroundColor.match(/[\d.]+/g).slice(0, 3).map(Number)
        const luminance = values => values.map(value => { const c = value / 255; return c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4 }).reduce((sum, value, index) => sum + value * [0.2126, 0.7152, 0.0722][index], 0)
        const background = luminance(rgb(element)), played = luminance(rgb(element.querySelector('.timeline-bars-played > span'))), upcoming = luminance(rgb(element.querySelector('.timeline-bars:not(.timeline-bars-played) > span')))
        const ratio = value => (Math.max(value, background) + .05) / (Math.min(value, background) + .05)
        return { played: ratio(played), upcoming: ratio(upcoming) }
      })
      assert(contrast.played >= 3 && contrast.upcoming >= 3, `${theme}: waveform contrast ${JSON.stringify(contrast)}`)
      const slider = player.locator('.playback-timeline input')
      await slider.focus()
      assert(await slider.evaluate(element => element === document.activeElement))
      await slider.press('ArrowRight')
      await page.waitForFunction(() => document.querySelector('audio')?.currentTime > 4)
      await stopPlayback(page, player)
      await page.close()
      console.log(`${theme}: controls work at 200% CSS zoom`)
    }
    {
      const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
      let starts = 0, position = 0, lost = false, releaseSeek, seekStarted
      const started = new Promise(resolve => { seekStarted = resolve })
      const held = new Promise(resolve => { releaseSeek = resolve })
      await page.route('**/api/v1/linux-audio-output/playlist/*', async route => {
        const action = new URL(route.request().url()).pathname.split('/').pop()
        if (action === 'mode') return route.fulfill({ json: { selected: 'test_sink' } })
        if (action === 'start') {
          starts++
          position = route.request().postDataJSON().position
          if (starts === 2) { seekStarted(); await held }
        }
        const phase = lost && action === 'status' ? 'device_lost' : action === 'stop' ? 'stopped' : 'playing'
        await route.fulfill({ json: { phase, position, duration: 20, message: phase === 'device_lost' ? 'Testovací zařízení odpojeno.' : '' } }).catch(() => {})
      })
      const rulesReady = page.waitForResponse(response => response.url().endsWith('/api/v1/playlist/rules') && response.ok())
      await page.goto(config.url)
      await rulesReady
      const player = page.locator('.persistent-player')
      await player.getByRole('button', { name: 'Přehrát playlist', exact: true }).click()
      await player.getByRole('button', { name: 'Pozastavit', exact: true }).waitFor()
      const slider = player.locator('.playback-timeline input')
      await player.locator('.timeline-bars').first().waitFor()
      const box = await slider.boundingBox()
      await page.mouse.click(box.x + box.width * .6, box.y + box.height / 2)
      await Promise.race([started, new Promise((_, reject) => { const timer = setTimeout(() => reject(Error('Device seek was not started')), 10000); timer.unref() })])
      assert.equal(await slider.getAttribute('aria-disabled'), 'true')
      assert(Number(await slider.inputValue()) > 10)
      const pendingValue = await slider.inputValue()
      await slider.press('ArrowRight')
      assert.equal(await slider.inputValue(), pendingValue, 'Pending keyboard seek must not move the range value')
      await page.mouse.click(box.x + box.width * .9, box.y + box.height / 2)
      assert.equal(await slider.inputValue(), pendingValue, 'Pending pointer seek must not move the range value')
      assert.equal(starts, 2)
      releaseSeek()
      await page.waitForFunction(() => document.querySelector('.persistent-player .playback-timeline input')?.getAttribute('aria-disabled') !== 'true')
      assert(Number(await slider.inputValue()) > 10)
      await player.getByRole('button', { name: 'Pozastavit', exact: true }).click()
      await player.getByRole('button', { name: 'Přehrát', exact: true }).click()
      await page.waitForFunction(() => document.querySelector('.persistent-player .player-primary')?.getAttribute('aria-label') === 'Pozastavit')
      assert.equal(starts, 3)
      lost = true
      await player.getByText('Testovací zařízení odpojeno.', { exact: false }).waitFor()
      await stopPlayback(page, player)
      await page.close()
      console.log('simulated native output: one seek, pending state, pause, resume and device loss passed')
    }
    {
      const first = await browser.newPage({ viewport: { width: 1280, height: 900 } })
      const second = await browser.newPage({ viewport: { width: 1280, height: 900 } })
      for (const page of [first, second]) {
        await page.route('**/api/v1/linux-audio-output/playlist/mode', route => route.fulfill({ json: { selected: null } }))
        const rulesReady = page.waitForResponse(response => response.url().endsWith('/api/v1/playlist/rules') && response.ok())
        await page.goto(config.url); await rulesReady
      }
      const firstPlayer = first.locator('.persistent-player')
      const secondPlayer = second.locator('.persistent-player')
      await firstPlayer.getByRole('button', { name: 'Přehrát playlist', exact: true }).click()
      await firstPlayer.getByRole('button', { name: 'Pozastavit', exact: true }).waitFor()
      await first.evaluate(() => { window.originalAudio = document.querySelector('audio') })
      const before = await first.locator('audio').first().evaluate(audio => audio.currentTime)
      await first.getByRole('button', { name: 'Zprávy', exact: true }).first().click()
      await first.waitForTimeout(1000)
      assert(await first.evaluate(() => document.querySelector('audio') === window.originalAudio))
      assert(await first.locator('audio').first().evaluate((audio, time) => audio.currentTime > time, before))
      await secondPlayer.getByRole('button', { name: 'Přehrát playlist', exact: true }).click()
      await secondPlayer.getByText(/Playlist už používá jiný přehrávač|Playlist se již přehrává v jiné kartě/).waitFor()
      assert.equal(await second.locator('audio').first().evaluate(audio => audio.paused), true)
      await stopPlayback(first, firstPlayer)
      await first.close()
      await second.waitForTimeout(1000)
      await secondPlayer.getByRole('button', { name: 'Přehrát playlist', exact: true }).click()
      await secondPlayer.getByRole('button', { name: 'Pozastavit', exact: true }).waitFor()
      await stopPlayback(second, secondPlayer)
      await second.close()
      console.log('navigation continuity and two-window ownership passed')
    }
    {
      const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
      await page.route('**/api/v1/linux-audio-output/playlist/mode', route => route.fulfill({ json: { selected: null } }))
      const rulesReady = page.waitForResponse(response => response.url().endsWith('/api/v1/playlist/rules') && response.ok())
      await page.goto(config.url)
      await rulesReady
      const list = await (await page.request.get(`${config.url}/api/v1/playlist`)).json()
      const removed = await page.request.post(`${config.url}/api/v1/playlist/entries/${list.entries[1].id}/remove`, { data: { expected_revision: list.revision } })
      assert.equal(removed.status(), 200)
      const [first, second] = (await removed.json()).entries
      let releaseFirst, firstRequested
      const firstSeen = new Promise(resolve => { firstRequested = resolve })
      const held = new Promise(resolve => { releaseFirst = resolve })
      await page.route('**/api/v1/playlist/entries/*/envelope', async route => {
        const id = new URL(route.request().url()).pathname.split('/')[5]
        if (id === first.id) { firstRequested(); await held }
        const peaks = id === first.id ? Array(256).fill(.9) : [...Array(255).fill(.3), .9]
        await route.fulfill({ json: { entry_id: id, peaks } }).catch(() => {})
      })
      const player = page.locator('.persistent-player')
      await player.getByRole('button', { name: 'Přehrát playlist', exact: true }).waitFor()
      await player.getByText('Načítám nebo ukládám pravidla…').waitFor({ state: 'hidden' })
      await player.getByRole('button', { name: 'Přehrát playlist', exact: true }).click()
      try {
        await Promise.race([firstSeen, new Promise((_, reject) => { const timer = setTimeout(() => reject(Error('First envelope was not requested')), 15000); timer.unref() })])
      } catch (error) {
        console.error('Player state:', await player.innerText())
        throw error
      }
      await player.getByRole('button', { name: 'Pozastavit', exact: true }).waitFor()
      await player.getByRole('button', { name: 'Další skladba', exact: true }).click()
      await page.waitForFunction(id => document.querySelector('audio')?.src.includes(id), second.id)
      const firstBar = player.locator('.timeline-bars').first().locator('span').first()
      await firstBar.waitFor()
      assert.equal(await firstBar.evaluate(element => element.style.height), '30%')
      await page.waitForFunction(() => {
        const track = document.querySelector('.persistent-player .timeline-track')
        const bars = track?.querySelector('.timeline-bars:not(.timeline-bars-played)')
        const expected = Math.max(8, Math.min(64, Math.floor(track.getBoundingClientRect().width / 3)))
        return bars?.children.length === expected && bars.lastElementChild?.style.height === '90%'
      })
      assert.equal(await player.locator('.timeline-bars').first().locator('span').last().evaluate(element => element.style.height), '90%')
      releaseFirst()
      await page.waitForTimeout(700)
      assert.equal(await firstBar.evaluate(element => element.style.height), '30%')
      assert.equal(await player.locator('.timeline-bars').first().locator('span').last().evaluate(element => element.style.height), '90%')
      await stopPlayback(page, player)
      await page.close()
      console.log('late envelope response cannot replace the current track')
    }
  } finally {
    if (browser) await browser.close()
    if (server.exitCode === null) {
      server.kill('SIGTERM')
      await new Promise(resolveExit => { server.once('exit', resolveExit); setTimeout(resolveExit, 5000) })
    }
    rmSync(directory, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
