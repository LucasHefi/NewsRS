const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const root = mkdtempSync(join(tmpdir(), 'newsrs-overview-player-'))
  const server = spawn(resolve('.venv/bin/python'), [
    resolve('tools/probes/overview_player_server.py'), '--disposable-test-data', root,
  ])
  let browser
  try {
    const { url } = await new Promise((done, fail) => {
      const timer = setTimeout(() => fail(Error('Fixture timeout')), 20000)
      let output = ''
      server.stdout.on('data', chunk => {
        output += chunk
        if (output.includes('\n')) {
          clearTimeout(timer)
          done(JSON.parse(output.split('\n')[0]))
        }
      })
      server.stderr.on('data', chunk => process.stderr.write(chunk))
    })
    browser = await chromium.launch({ headless: false, executablePath: '/opt/google/chrome/google-chrome', args: ['--no-sandbox', '--mute-audio', '--disable-gpu', '--force-renderer-accessibility', '--disable-background-networking'] })
    const checks = []
    for (const [width, theme] of [[390, 'dark']]) {
      const context = await browser.newContext({ viewport: { width, height: 900 }, reducedMotion: 'reduce' })
      await context.addInitScript(theme => localStorage.setItem('newsrs-theme', theme), theme)
      const page = await context.newPage()
      let disconnected = false, unavailable = false
      let monitor = { selected: 'probe_secondary', enabled: false, volume: 70, state: 'off', message: '' }
      let writes = 0
      const outputs = [{ id: 'probe_main', label: 'Testovací hlavní výstup', kind: 'physical' },
        { id: 'probe_secondary', label: 'Testovací odposlech', kind: 'physical' },
        { id: 'newsrs_obs', label: 'NewsRS → OBS', kind: 'obs' }]
      await page.route('**/api/v1/linux-audio-output', route => unavailable
        ? route.fulfill({ status: 503, json: { detail: 'Testovací výpadek' } })
        : route.fulfill({ json: { state: 'ready', selected: 'probe_main', virtual: 'ready', obs_source: 'newsrs_obs.monitor',
          playback: { locked: true, native: { device: 'probe_main', phase: 'playing' } },
          devices: disconnected ? outputs.filter(device => device.id !== 'probe_secondary') : outputs } }))
      await page.route('**/api/v1/linux-audio-output/monitor', route => {
        if (route.request().method() === 'PUT') {
          writes++
          const data = route.request().postDataJSON()
          assert.deepEqual(data, { enabled: true })
          monitor = { ...monitor, ...data, state: 'active' }
        }
        return route.fulfill({ json: monitor })
      })
      await page.goto(url)
      await page.bringToFront()
      const stream = page.locator('.nav-item').filter({ hasText: /^Stream$/ })
      await stream.focus()
      await stream.press('Enter')
      const scenes = page.getByRole('button', { name: 'Scény a zvuk', exact: true })
      await scenes.focus()
      await scenes.press('Enter')
      const panel = page.locator('#stream-audio-output')
      await panel.getByRole('status').filter({ hasText: 'Hlavní výstup je otevřený' }).waitFor()
      const select = panel.getByLabel('Zařízení odposlechu')
      assert.deepEqual(await select.locator('option').evaluateAll(items => items.map(item => item.value)), ['', 'probe_secondary'])
      const enable = panel.getByRole('switch', { name: 'Odposlech' })
      await enable.focus()
      await enable.press('Enter')
      await panel.getByRole('status').filter({ hasText: 'Odposlech je aktivní' }).waitFor()
      assert.equal(await enable.getAttribute('aria-checked'), 'true')
      assert.equal(writes, 1)
      disconnected = true
      monitor = { ...monitor, enabled: false, state: 'error', message: 'Testovací odebrání' }
      await panel.getByText('Zařízení odposlechu je odpojené').waitFor()
      await panel.getByText('Hlavní výstup dál hraje.', { exact: false }).waitFor()
      await panel.getByRole('status').filter({ hasText: 'Hlavní výstup je otevřený' }).waitFor()
      assert.equal(await enable.getAttribute('aria-disabled'), 'true')
      await page.waitForTimeout(3400)
      const geometry = await panel.evaluate(panel => {
        const main = panel.closest('main')
        return { width: main.clientWidth, scroll: main.scrollWidth, pageWidth: document.documentElement.scrollWidth }
      })
      assert.ok(geometry.scroll <= geometry.width + 1 && geometry.pageWidth <= width + 1, JSON.stringify(geometry))
      unavailable = true
      await panel.getByText('Stav hlavního výstupu je neznámý').waitFor()
      assert.equal(await panel.getByLabel('Zařízení hlavního výstupu').isDisabled(), true)
      unavailable = false
      const restore = panel.getByRole('button', { name: 'Obnovit stav zvuku' })
      await restore.focus()
      await page.waitForTimeout(2200)
      await restore.press('Enter')
      await panel.getByRole('status').filter({ hasText: 'Hlavní výstup je otevřený' }).waitFor()
      assert.ok(await restore.evaluate(button => document.activeElement === button))
      checks.push({ width, theme, monitor_cannot_select_main_or_obs: true, loss_keeps_main_active: true,
        keyboard_toggle: true, failure_and_refresh: true, viewport_fits: true })
      await context.close()
    }
    console.log(JSON.stringify({ ok: true, simulated_audio_api: true, isolated_rest_of_application: true, checks }))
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
