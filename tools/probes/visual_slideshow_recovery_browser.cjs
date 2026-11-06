#!/usr/bin/env node
// Exercise media failure and recovery against disposable synthetic data only.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve, isAbsolute } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const option = flag => { const i = process.argv.indexOf(flag); return i < 0 ? undefined : process.argv[i + 1] }
  const chromiumPath = option('--chromium')
  if (!process.argv.includes('--run-disposable-browser') || !isAbsolute(chromiumPath || '')) {
    throw new Error('Use --run-disposable-browser --chromium /absolute/path')
  }
  const root = resolve(__dirname, '../..')
  const dir = mkdtempSync(join(tmpdir(), 'newsrs-slide-recovery-'))
  const server = spawn(process.env.NEWSRS_TEST_PYTHON || join(root, '.venv/bin/python'), [join(__dirname, 'visual_text_layers_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const origin = await new Promise((resolveOrigin, reject) => {
      let text = ''; const timer = setTimeout(() => reject(new Error('Server timeout')), 60000)
      server.stdout.on('data', data => { text += data; const line = text.split('\n')[0]; if (line.startsWith('http://127.0.0.1:')) { clearTimeout(timer); resolveOrigin(line) } })
      server.stderr.on('data', data => process.stderr.write(data))
      server.on('exit', code => { clearTimeout(timer); reject(new Error('Server exit ' + code)) })
    })
    async function api(path, options) {
      const response = await fetch(origin + path, options)
      if (!response.ok) throw new Error(`API ${path}: ${response.status}`)
      return response.json()
    }
    const assets = await api('/api/v1/visual/assets')
    const image = assets.find(item => item.title === 'Testovaci-logo')
    assert(image)
    // Two-second, muted synthetic green VP8 WebM; never sourced from user files.
    const videoBytes = Buffer.from([
      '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',
    ].join(''), 'base64')
    const video = await api('/api/v1/visual/assets', { method: 'POST', headers: { 'Content-Type': 'application/octet-stream', 'X-NewsRS-Title': 'synthetic-video' }, body: videoBytes })
    async function scene(name, asset) {
      return api('/api/v1/visual/scenes', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, items: [{ asset_id: asset.id, duration_seconds: 600, fit: 'contain' }] }) })
    }
    const imageScene = await scene('Obrazek', image), videoScene = await scene('Video', video)
    async function overlayScene(name, asset) {
      return api('/api/v1/visual/scenes', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, items: [], overlays: [{ asset_id: asset.id, x_percent: 10, y_percent: 10, width_percent: 40, opacity_percent: 100 }] }) })
    }
    const overlayImageScene = await overlayScene('Obrazová vrstva', image), overlayVideoScene = await overlayScene('Video vrstva', video)
    const shortScene = await api('/api/v1/visual/scenes', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: 'Stridani', items: [
      { asset_id: image.id, duration_seconds: 2, fit: 'contain' }, { asset_id: video.id, duration_seconds: 600, fit: 'contain' },
    ] }) })
    const shortVideoScene = await api('/api/v1/visual/scenes', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: 'Stridani videa', items: [
      { asset_id: video.id, duration_seconds: 2, fit: 'contain' }, { asset_id: image.id, duration_seconds: 600, fit: 'contain' },
    ] }) })
    const bridge = await api('/api/v1/obs/visual-bridge/start', { method: 'POST', headers: { 'Content-Type': 'application/json', Origin: origin },
      body: JSON.stringify({ scene_id: imageScene.id, allow_local_clients: true, allow_current: false }) })
    assert.equal(bridge.status, 'running'); assert(Number.isInteger(bridge.port) && bridge.port > 0)
    browser = await chromium.launch({ headless: true, executablePath: chromiumPath, args: ['--no-sandbox'] })
    const imagePage = await browser.newPage(), videoPage = await browser.newPage(), hungPage = await browser.newPage(), shortPage = await browser.newPage(), bridgePage = await browser.newPage(), stalledVideoPage = await browser.newPage(), shortVideoPage = await browser.newPage(), overlayImagePage = await browser.newPage(), overlayVideoPage = await browser.newPage(), overlayHealthyPage = await browser.newPage()
    let imageBlocked = true, videoBlocked = true, hungBlocked = true, bridgeBlocked = true, releaseHeld
    let imageRequests = 0, videoRequests = 0, hungRequests = 0, shortRequests = 0, bridgeRequests = 0, visualBundleRequests = 0, stalledVideoRequests = 0
    let overlayImageRequests = 0, overlayVideoRequests = 0, healthyOverlayRequests = 0, releaseOverlayImage
    const bridgeStatuses = []
    bridgePage.on('response', response => { if (response.url().includes(`/api/v1/visual/assets/${image.id}/content?`)) bridgeStatuses.push(response.status()) })
    await imagePage.route(`**/api/v1/visual/assets/${image.id}/content?*`, route => {
      imageRequests++; return imageBlocked ? route.fulfill({ status: 404, body: 'missing' }) : route.continue()
    })
    await videoPage.route(`**/api/v1/visual/assets/${video.id}/content?*`, route => {
      videoRequests++; return videoBlocked ? route.fulfill({ status: 404, body: 'missing' }) : route.continue()
    })
    await stalledVideoPage.route(`**/api/v1/visual/assets/${video.id}/content?*`, route => { stalledVideoRequests++; return route.continue() })
    await overlayImagePage.route(`**/api/v1/visual/assets/${image.id}/content?*`, async route => {
      overlayImageRequests++
      if (overlayImageRequests === 1) { await new Promise(done => { releaseOverlayImage = done }); await route.abort().catch(() => {}) }
      else await route.continue()
    })
    await overlayVideoPage.route(`**/api/v1/visual/assets/${video.id}/content?*`, route => { overlayVideoRequests++; return route.continue() })
    await overlayHealthyPage.route(`**/api/v1/visual/assets/${video.id}/content?*`, route => { healthyOverlayRequests++; return route.continue() })
    await hungPage.route(`**/api/v1/visual/assets/${image.id}/content?*`, async route => {
      hungRequests++
      if (hungBlocked) { await new Promise(done => { releaseHeld = done }); try { await route.abort() } catch {} }
      else await route.continue()
    })
    await shortPage.route(`**/api/v1/visual/assets/${image.id}/content?*`, route => { shortRequests++; return route.fulfill({ status: 404, body: 'missing' }) })
    await bridgePage.route(`**/api/v1/visual/assets/${image.id}/content?*`, route => { bridgeRequests++; return bridgeBlocked ? route.fulfill({ status: 404, body: 'missing' }) : route.continue() })
    await bridgePage.route('**/visual.js', route => { visualBundleRequests++; return route.continue() })
    const open = (page, value) => page.goto(origin + '/?newsrs_visual_scene=' + encodeURIComponent(value.id))
    await Promise.all([open(imagePage, imageScene), open(videoPage, videoScene), open(hungPage, imageScene), open(shortPage, shortScene), open(stalledVideoPage, videoScene), open(shortVideoPage, shortVideoScene),
      bridgePage.goto(`http://127.0.0.1:${bridge.port}/?newsrs_visual_scene=${encodeURIComponent(imageScene.id)}`), open(overlayImagePage, overlayImageScene), open(overlayVideoPage, overlayVideoScene), open(overlayHealthyPage, overlayVideoScene)])
    const fallback = page => page.getByRole('status').filter({ hasText: 'Médium není k dispozici' })
    const overlayFallback = page => page.getByRole('status').filter({ hasText: 'Obrazová vrstva není dostupná.' })
    const overlayRecovery = (async () => {
      for (const page of [overlayVideoPage, overlayHealthyPage]) await page.evaluate(() => Object.defineProperty(document, 'hidden', { configurable: true, get: () => false }))
      await overlayVideoPage.waitForFunction(() => { const v = document.querySelector('.scene-image-layer video'); return v && !v.paused && v.currentTime > .1 }, null, { timeout: 10000 })
      await overlayHealthyPage.waitForFunction(() => { const v = document.querySelector('.scene-image-layer video'); return v && !v.paused && v.currentTime > .1 }, null, { timeout: 10000 })
      await overlayVideoPage.evaluate(() => {
        const v = document.querySelector('.scene-image-layer video'), time = v.currentTime
        window.__overlayVideo = v
        Object.defineProperty(v, 'currentTime', { configurable: true, get: () => time })
        Object.defineProperty(document, 'hidden', { configurable: true, get: () => true })
      })
      await overlayFallback(overlayImagePage).waitFor({ timeout: 22000 }); releaseOverlayImage()
      await overlayVideoPage.waitForTimeout(16000)
      assert.equal(await overlayFallback(overlayVideoPage).count(), 0)
      await overlayVideoPage.evaluate(() => Object.defineProperty(document, 'hidden', { configurable: true, get: () => false }))
      await overlayFallback(overlayVideoPage).waitFor({ timeout: 22000 })
      await Promise.all([
        overlayImagePage.waitForFunction(() => { const img = document.querySelector('.scene-image-layer img'); return img && img.complete && img.naturalWidth > 0 }, null, { timeout: 40000 }),
        overlayVideoPage.waitForFunction(() => { const v = document.querySelector('.scene-image-layer video'); return v && v !== window.__overlayVideo && !v.paused && v.currentTime > .1 }, null, { timeout: 40000 }),
      ])
      assert(overlayImageRequests >= 2); assert.equal(overlayVideoRequests, 2)
      assert.equal(await overlayFallback(overlayImagePage).count(), 0); assert.equal(await overlayFallback(overlayVideoPage).count(), 0)
      assert.equal(healthyOverlayRequests, 1)
      assert.equal(await overlayFallback(overlayHealthyPage).count(), 0)
    })()
    const switchedVideo = (async () => {
      await shortVideoPage.waitForFunction(() => { const v = document.querySelector('.scene-output video'); return v && !v.paused && v.currentTime > .1 }, null, { timeout: 5000 })
      await shortVideoPage.evaluate(() => {
        const v = document.querySelector('.scene-output video'), time = v.currentTime
        Object.defineProperty(document, 'hidden', { configurable: true, get: () => false })
        Object.defineProperty(v, 'currentTime', { configurable: true, get: () => time })
      })
      await shortVideoPage.locator('.scene-output img').waitFor({ timeout: 5000 })
      await shortVideoPage.waitForTimeout(17000)
      assert.equal(await fallback(shortVideoPage).count(), 0)
      assert.equal(await shortVideoPage.locator('.scene-output img').count(), 1)
    })()
    switchedVideo.catch(() => {})
    await Promise.all([fallback(imagePage).waitFor(), fallback(videoPage).waitFor(), fallback(shortPage).waitFor(), fallback(bridgePage).waitFor()])
    await shortPage.locator('.scene-output video').waitFor({ timeout: 5000 })
    assert.equal(imageRequests, 1); assert.equal(videoRequests, 1)
    imageBlocked = false; videoBlocked = false; bridgeBlocked = false
    await fallback(hungPage).waitFor({ timeout: 20000 })
    assert.equal(hungRequests, 1)
    hungBlocked = false; releaseHeld()
    const stableVideo = (async () => {
      await videoPage.locator('.scene-output video').waitFor({ timeout: 25000 })
      await videoPage.waitForFunction(() => { const video = document.querySelector('.scene-output video'); return video && !video.paused && video.currentTime > 0.1 }, null, { timeout: 10000 })
      await videoPage.evaluate(() => { window.__testedVideo = document.querySelector('.scene-output video') })
      await videoPage.waitForTimeout(31000)
      assert.equal(await videoPage.evaluate(() => window.__testedVideo === document.querySelector('.scene-output video') && !window.__testedVideo.paused), true)
      assert.equal(videoRequests, 2)
    })()
    const stalledVideo = (async () => {
      await stalledVideoPage.waitForFunction(() => { const v = document.querySelector('.scene-output video'); return v && !v.paused && v.currentTime > 0.1 }, null, { timeout: 10000 })
      await stalledVideoPage.evaluate(() => {
        const v = document.querySelector('.scene-output video'), time = v.currentTime
        window.__stalledVideo = v
        Object.defineProperty(v, 'currentTime', { configurable: true, get: () => time })
        Object.defineProperty(document, 'hidden', { configurable: true, get: () => true })
      })
      await stalledVideoPage.waitForTimeout(16000)
      assert.equal(await fallback(stalledVideoPage).count(), 0, 'hidden pages must not be considered stalled')
      await stalledVideoPage.evaluate(() => Object.defineProperty(document, 'hidden', { configurable: true, get: () => false }))
      await fallback(stalledVideoPage).waitFor({ timeout: 20000 })
      assert.equal(stalledVideoRequests, 1)
      await stalledVideoPage.waitForFunction(() => { const v = document.querySelector('.scene-output video'); return v && v !== window.__stalledVideo && !v.paused && v.currentTime > .1 }, null, { timeout: 40000 })
      assert.equal(stalledVideoRequests, 2)
      assert.equal(await fallback(stalledVideoPage).count(), 0)
    })()
    const loadedImage = page => page.waitForFunction(() => { const img = document.querySelector('.scene-output img'); return img && img.complete && img.naturalWidth > 0 }, null, { timeout: 45000 })
    await Promise.all([
      loadedImage(imagePage),
      stableVideo,
      stalledVideo,
      overlayRecovery,
      switchedVideo,
      loadedImage(hungPage),
      loadedImage(bridgePage),
    ])
    await videoPage.waitForFunction(() => { const video = document.querySelector('.scene-output video'); return video && !video.paused && video.currentTime > 0.1 }, null, { timeout: 10000 })
    assert(imageRequests >= 2 && videoRequests === 2 && hungRequests >= 2 && bridgeRequests >= 2 && visualBundleRequests >= 1)
    assert(bridgeStatuses.includes(404) && bridgeStatuses.includes(200))
    assert.equal(shortRequests, 1)
    assert.equal(await shortPage.locator('.scene-output video').count(), 1)
    assert.equal(await fallback(imagePage).count(), 0); assert.equal(await fallback(videoPage).count(), 0); assert.equal(await fallback(hungPage).count(), 0)
    const stopped = await api('/api/v1/obs/visual-bridge/stop', { method: 'POST', headers: { Origin: origin } })
    assert.equal(stopped.status, 'stopped')
    let bridgeStalledVideoRecovers = false, bridgeStalledOverlayRecovers = false
    if (process.argv.includes('--bridge-stall')) {
      const nextBridge = await api('/api/v1/obs/visual-bridge/start', { method: 'POST', headers: { 'Content-Type': 'application/json', Origin: origin },
        body: JSON.stringify({ scene_id: videoScene.id, allow_local_clients: true, allow_current: false }) })
      assert.equal(nextBridge.status, 'running')
      const bridgeVideoPage = await browser.newPage(); let requests = 0
      await bridgeVideoPage.route(`**/api/v1/visual/assets/${video.id}/content?*`, route => { requests++; return route.continue() })
      await bridgeVideoPage.goto(`http://127.0.0.1:${nextBridge.port}/?newsrs_visual_scene=${encodeURIComponent(videoScene.id)}`)
      await bridgeVideoPage.waitForFunction(() => { const v = document.querySelector('.scene-output video'); return v && !v.paused && v.currentTime > .1 }, null, { timeout: 10000 })
      await bridgeVideoPage.evaluate(() => {
        const v = document.querySelector('.scene-output video'), time = v.currentTime
        window.__stalledBridgeVideo = v
        Object.defineProperty(document, 'hidden', { configurable: true, get: () => false })
        Object.defineProperty(v, 'currentTime', { configurable: true, get: () => time })
      })
      await fallback(bridgeVideoPage).waitFor({ timeout: 20000 })
      assert.equal(requests, 1)
      await bridgeVideoPage.waitForFunction(() => { const v = document.querySelector('.scene-output video'); return v && v !== window.__stalledBridgeVideo && !v.paused && v.currentTime > .1 }, null, { timeout: 40000 })
      assert.equal(requests, 2)
      assert.equal(await fallback(bridgeVideoPage).count(), 0)
      assert.equal((await api('/api/v1/obs/visual-bridge/stop', { method: 'POST', headers: { Origin: origin } })).status, 'stopped')
      bridgeStalledVideoRecovers = true
      const overlayBridge = await api('/api/v1/obs/visual-bridge/start', { method: 'POST', headers: { 'Content-Type': 'application/json', Origin: origin },
        body: JSON.stringify({ scene_id: overlayVideoScene.id, allow_local_clients: true, allow_current: false }) })
      assert.equal(overlayBridge.status, 'running')
      const bridgeOverlayPage = await browser.newPage(); let overlayRequests = 0
      await bridgeOverlayPage.route(`**/api/v1/visual/assets/${video.id}/content?*`, route => { overlayRequests++; return route.continue() })
      await bridgeOverlayPage.goto(`http://127.0.0.1:${overlayBridge.port}/?newsrs_visual_scene=${encodeURIComponent(overlayVideoScene.id)}`)
      await bridgeOverlayPage.waitForFunction(() => { const v = document.querySelector('.scene-image-layer video'); return v && !v.paused && v.currentTime > .1 }, null, { timeout: 10000 })
      await bridgeOverlayPage.evaluate(() => {
        const v = document.querySelector('.scene-image-layer video'), time = v.currentTime
        window.__stalledBridgeOverlay = v
        Object.defineProperty(document, 'hidden', { configurable: true, get: () => false })
        Object.defineProperty(v, 'currentTime', { configurable: true, get: () => time })
      })
      await overlayFallback(bridgeOverlayPage).waitFor({ timeout: 20000 })
      assert.equal(overlayRequests, 1)
      await bridgeOverlayPage.waitForFunction(() => { const v = document.querySelector('.scene-image-layer video'); return v && v !== window.__stalledBridgeOverlay && !v.paused && v.currentTime > .1 }, null, { timeout: 40000 })
      assert.equal(overlayRequests, 2); assert.equal(await overlayFallback(bridgeOverlayPage).count(), 0)
      assert.equal((await api('/api/v1/obs/visual-bridge/stop', { method: 'POST', headers: { Origin: origin } })).status, 'stopped')
      bridgeStalledOverlayRecovers = true
    }
    console.log(JSON.stringify({ ok: true, synthetic_data: true, image_recovers_after_404: true, video_recovers_and_plays_after_404: true,
      stalled_image_times_out_and_recovers: true, healthy_video_not_restarted_after_31_seconds: true, stalled_video_recovers: true, hidden_video_not_false_failed: true, stale_video_watch_cancelled_on_slide_change: true, retry_cancelled_when_slide_changes: true,
      stalled_overlay_image_and_video_recover: true, hidden_overlay_not_false_failed: true, healthy_overlay_not_restarted: true,
      image_recovers_through_visual_bridge: true, bridge_stalled_video_recovers: bridgeStalledVideoRecovers, bridge_stalled_overlay_recovers: bridgeStalledOverlayRecovers, visual_bridge_stopped: true, scene_duration_seconds: 600, imageRequests, videoRequests,
      hungRequests, shortRequests, bridgeRequests, bridgeStatuses, visualBundleRequests, browser_version: browser.version() }))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM')
    await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit', done); setTimeout(done, 5000) })
    rmSync(dir, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
