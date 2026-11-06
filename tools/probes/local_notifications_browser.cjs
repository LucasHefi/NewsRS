#!/usr/bin/env node
// UI check with simulated notification permission and synthetic alert snapshots.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const flag = process.argv.indexOf('--run-disposable-browser'), index = process.argv.indexOf('--chromium')
  const realNotifications = process.argv.includes('--real-notification-api')
  if (flag < 0 || index < 0 || !process.argv[index + 1]?.startsWith('/')) throw new Error('Use --run-disposable-browser --chromium /absolute/path/to/chromium')
  const root = resolve(__dirname, '../..'), dir = mkdtempSync(join(tmpdir(), 'newsrs-notice-ui-'))
  const server = spawn(process.env.NEWSRS_TEST_PYTHON || join(root, '.venv/bin/python'), [join(__dirname, 'visual_text_layers_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const origin = await new Promise((resolveOrigin, reject) => {
      let text = ''; const timer = setTimeout(() => reject(new Error('Server timeout')), 60000)
      server.stdout.on('data', data => { text += data; const line = text.split('\n')[0]; if (line.startsWith('http://127.0.0.1:')) { clearTimeout(timer); resolveOrigin(line) } })
      server.stderr.on('data', data => process.stderr.write(data))
      server.on('exit', code => { clearTimeout(timer); reject(new Error('Server exit ' + code)) })
    })
    browser = await chromium.launch({ headless: true, executablePath: process.argv[index + 1], args: ['--no-sandbox'] })
    const context = await browser.newContext()
    if (realNotifications) await context.grantPermissions(['notifications'], { origin })
    await context.addInitScript(real => {
      const schedule = window.setTimeout.bind(window)
      window.setTimeout = (callback, delay, ...args) => schedule(callback, delay === 30000 || delay === 10000 || delay === 5000 ? 150 : delay, ...args)
      window.__notices = []; window.__nativeShown = 0; window.__nativeErrors = 0; window.__permissionRequests = 0; window.__nextPermission = 'granted'
      if (real) {
        const NativeNotification = window.Notification
        class ObservedNotification extends NativeNotification {
          static requestPermission() { window.__permissionRequests++; return NativeNotification.requestPermission() }
          constructor(title, options) {
            super(title, options); window.__notices.push({ title, body: options.body, tag: options.tag })
            this.addEventListener('show', () => window.__nativeShown++)
            this.addEventListener('error', () => window.__nativeErrors++)
          }
        }
        Object.defineProperty(window, 'Notification', { value: ObservedNotification, configurable: true, writable: true })
      } else {
        class TestNotification {
          static permission = 'default'
          static async requestPermission() { window.__permissionRequests++; TestNotification.permission = window.__nextPermission; return TestNotification.permission }
          constructor(title, options) { window.__notices.push({ title, body: options.body, tag: options.tag }) }
        }
        Object.defineProperty(window, 'Notification', { value: TestNotification, configurable: true, writable: true })
      }
    }, realNotifications)
    const page = await context.newPage()
    let polls = 0, fail = false, obsFail = false
    let data = { observed_at: '2026-11-03T12:00:00Z', gpu_observed_at: '2026-11-03T12:00:00Z', issues: [], thresholds: { revision: 0, disk_warning_mib: 1024, disk_critical_mib: 256, gpu_warning_c: 85, gpu_critical_c: 95 }, checks: { disk: 'available', obs: 'not_monitored', gpu: 'available', feeds: 'available', jobs: 'available' } }
    await page.route('**/api/v1/alerts', route => { polls++; return route.fulfill(fail ? { status: 503, json: { detail: 'SENSITIVE secret https://example.test' } } : { status: 200, json: { ...data, observed_at: new Date().toISOString(), gpu_observed_at: new Date().toISOString() } }) })
    await page.route('**/api/v1/obs-alert-history?*', route => route.fulfill({ json: { enabled:true, revision:1, state:'active', broker_configured:true, last_attempt_at:new Date().toISOString(), last_success_at:new Date().toISOString(), next_before:null, events:[] } }))
    await page.route('**/api/v1/obs/broker/check', route => route.fulfill(obsFail ? { status: 503, json: { detail: 'SENSITIVE OBS secret' } } : { status: 200, json: {
      port: 4455, obs_version: '33', websocket_version: '5', active: true, reconnecting: false, duration_ms: 1,
      output_bytes: 10, skipped_frames: 0, total_frames: 30, current_scene: 'SENSITIVE SCENE', scenes: ['SENSITIVE SCENE'], scenes_truncated: false,
      width: 1920, height: 1080, fps_numerator: 30, fps_denominator: 1, checked_at: new Date().toISOString(),
    } }))
    await page.goto(origin)
    const bell = page.getByRole('button', { name: /^Upozornění:/ })
    await bell.click()
    const panel = page.getByRole('region', { name: 'Centrum upozornění' })
    await panel.getByText('Ve sledovaných oblastech nejsou aktuální upozornění.').waitFor()
    assert.equal(await page.evaluate(() => window.__permissionRequests), 0)
    await panel.getByRole('button', { name: 'Zapnout systémová upozornění' }).click()
    await panel.getByText('Systémová upozornění jsou zapnutá pro tuto kartu.').waitFor()
    assert.equal(await page.evaluate(() => window.__permissionRequests), 1)
    assert.equal(await page.evaluate(() => window.__notices.length), 0)
    const second = await context.newPage()
    await second.route('**/api/v1/alerts', route => route.fulfill({ status: 200, json: { ...data, observed_at: new Date().toISOString(), gpu_observed_at: new Date().toISOString() } }))
    await second.goto(origin)
    await second.getByRole('button', { name: /^Upozornění:/ }).click()
    await second.getByRole('button', { name: 'Zapnout systémová upozornění' }).waitFor()
    assert.equal(await second.evaluate(() => window.__permissionRequests), 0)
    assert.equal(await second.evaluate(() => window.__notices.length), 0)
    await second.close()
    async function notices(count) { await page.waitForFunction(expected => window.__notices.length === expected, count, { timeout: 10000 }) }
    async function twoPolls() {
      const before = polls, deadline = Date.now() + 10000
      while (polls < before + 2) { if (Date.now() > deadline) throw new Error('Alert polling stopped'); await new Promise(done => setTimeout(done, 100)) }
    }
    data = { ...data, issues: [{ key: 'disk', severity: 'warning', count: 1, available_bytes: 500000000, secret: 'SENSITIVE' }] }
    await notices(1); await twoPolls(); assert.equal(await page.evaluate(() => window.__notices.length), 1)
    data = { ...data, issues: [{ key: 'disk', severity: 'critical', count: 1, available_bytes: 100000000 }] }
    await notices(2)
    assert.match((await page.evaluate(() => window.__notices[1].body)), /úložiště \(kritické\)/)
    data = { ...data, issues: [], checks: { ...data.checks, disk: 'unknown' } }
    await twoPolls(); assert.equal(await page.evaluate(() => window.__notices.length), 2)
    data = { ...data, issues: [{ key: 'disk', severity: 'critical', count: 1, available_bytes: 100000000 }], checks: { ...data.checks, disk: 'available' } }
    await twoPolls(); assert.equal(await page.evaluate(() => window.__notices.length), 2)
    data = { ...data, issues: [] }
    await notices(3)
    assert.match((await page.evaluate(() => window.__notices[2].body)), /V poslední kontrole již nejsou hlášena/)
    fail = true; await notices(4)
    fail = false; await notices(5)
    data = { ...data, issues: [{ key: 'gpu_temperature', severity: 'critical', count: 1, highest_celsius: 97 }] }
    await notices(6)
    data = { ...data, issues: [{ key: 'gpu_temperature', severity: 'warning', count: 1, highest_celsius: 87 }], checks: { ...data.checks, gpu: 'partial' } }
    await twoPolls(); assert.equal(await page.evaluate(() => window.__notices.length), 6)
    data = { ...data, issues: [{ key: 'gpu_temperature', severity: 'critical', count: 1, highest_celsius: 97 }], checks: { ...data.checks, gpu: 'available' } }
    await twoPolls(); assert.equal(await page.evaluate(() => window.__notices.length), 6)
    data = { ...data, issues: [{ key: 'gpu_temperature', severity: 'warning', count: 1, highest_celsius: 87 }] }
    await notices(7)
    data = { ...data, issues: [] }
    await notices(8)
    await page.getByRole('button', { name: 'Stream', exact: true }).first().click()
    const obsPanel = page.locator('section.panel').filter({ has: page.getByRole('heading', { name: 'Stav OBS', exact: true }) })
    await obsPanel.getByLabel('Oddělená místní čtecí služba').check()
    await obsPanel.getByRole('button', { name: 'Spustit sledování' }).click()
    await obsPanel.getByText('Sledování je zapnuté.', { exact: false }).waitFor()
    await twoPolls(); assert.equal(await page.evaluate(() => window.__notices.length), 8)
    obsFail = true; await notices(9)
    await obsPanel.getByRole('button', { name: 'Zastavit sledování' }).click()
    await twoPolls(); assert.equal(await page.evaluate(() => window.__notices.length), 9)
    await obsPanel.getByRole('button', { name: 'Spustit sledování' }).click()
    await twoPolls(); assert.equal(await page.evaluate(() => window.__notices.length), 9)
    obsFail = false; await notices(10)
    await obsPanel.getByRole('button', { name: 'Zastavit sledování' }).click()
    const all = await page.evaluate(() => window.__notices)
    assert(all.every(item => item.tag === 'newsrs-sledovane-stavy' && !/SENSITIVE|example\.test/.test(item.body)))
    await panel.getByRole('button', { name: 'Vypnout systémová upozornění' }).click()
    data = { ...data, issues: [{ key: 'disk', severity: 'warning', count: 1, available_bytes: 500000000 }] }
    await twoPolls(); assert.equal(await page.evaluate(() => window.__notices.length), 10)
    if (!realNotifications) {
      await page.evaluate(() => { window.__nextPermission = 'denied'; Notification.permission = 'denied' })
      await panel.getByRole('button', { name: 'Zapnout systémová upozornění' }).click()
      await panel.getByText('Prohlížeč systémová upozornění nepovolil.').waitFor()
      assert.equal(await page.evaluate(() => window.__permissionRequests), 2)
    }
    await page.waitForTimeout(200)
    const nativeEvents = await page.evaluate(() => ({ shown: window.__nativeShown, errors: window.__nativeErrors }))
    if (realNotifications) assert.equal(nativeEvents.errors, 0)
    console.log(JSON.stringify({ ok: true, synthetic_snapshots: true, notification_api_simulated: !realNotifications, native_notification_constructor: realNotifications, native_show_events: realNotifications ? nativeEvents.shown : null, explicit_opt_in: true, baseline_silent: true,
      change_deduplication: true, escalation: true, unknown_does_not_recover: true, partial_gpu_does_not_downgrade: true, recovery_and_backend_failure: true, obs_monitoring_and_recovery: true, independent_obs_monitor_stop_does_not_clear: true, disabled_silent: true,
      denied_permission: !realNotifications, second_tab_off_by_default: true, no_secret_in_notice: true, packaged_backend_and_ui: Boolean(process.env.NEWSRS_TEST_BACKEND_ROOT && process.env.NEWSRS_TEST_WEB_ROOT) }))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM')
    await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit', done); setTimeout(done, 5000) })
    rmSync(dir, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
