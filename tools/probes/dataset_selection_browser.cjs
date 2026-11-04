#!/usr/bin/env node
// Disposable desktop restarts, browser state and recovery; no user's data are opened.
const { chromium } = require('playwright')
const { spawn, spawnSync } = require('node:child_process')
const { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, unlinkSync, writeFileSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const arg = process.argv.indexOf('--chromium')
  if (!process.argv.includes('--run-disposable-browser') || arg < 0 || !process.argv[arg + 1]?.startsWith('/')) throw Error('Explicit disposable test and absolute Chromium required')
  const root = resolve(__dirname, '../..'), dir = mkdtempSync(join(tmpdir(), 'newsrs-dataset-browser-'))
  const python = process.env.NEWSRS_TEST_PYTHON || join(root, '.venv/bin/python')
  const backend = process.env.NEWSRS_TEST_BACKEND_ROOT || join(root, 'backend')
  const web = process.env.NEWSRS_TEST_WEB_ROOT || join(root, 'frontend/dist')
  const flatpak = process.env.NEWSRS_TEST_FLATPAK === '1'
  if (flatpak && !process.env.FLATPAK_USER_DIR?.startsWith('/tmp/')) throw Error('Expected a disposable Flatpak installation')
  const seed = spawnSync(python, [join(__dirname, 'dataset_selection_fixture.py'), '--disposable-test-data', dir], { encoding: 'utf8', env: process.env, timeout: 60000 })
  if (seed.status !== 0) { rmSync(dir, { recursive: true, force: true }); throw Error('Fixture failed: ' + seed.stderr.slice(-1500)) }
  const fixture = JSON.parse(seed.stdout), commands = join(dir, 'bin'), home = join(dir, 'home')
  mkdirSync(commands, { mode: 0o700 }); mkdirSync(home, { mode: 0o700 })
  writeFileSync(join(commands, 'zenity'), '#!/bin/sh\ncase "$1" in\n --info) while [ ! -e "$TEST_ROOT/stop" ]; do /bin/sleep 0.05; done; exit 0;;\n --question) printf x >> "$TEST_ROOT/questions"; exit 0;;\n --error) printf x >> "$TEST_ROOT/errors"; exit 0;;\n *) exit 1;;\nesac\n', { mode: 0o700 })
  writeFileSync(join(commands, 'xdg-open'), '#!/bin/sh\nprintf "%s" "$1" > "$TEST_ROOT/url"\n', { mode: 0o700 })
  const env = { ...process.env, HOME: home, XDG_DATA_HOME: join(home, 'data'), XDG_CONFIG_HOME: join(home, 'config'),
    XDG_CACHE_HOME: join(home, 'cache'), NEWSRS_DATA_DIR: join(dir, 'data'), PYTHONPATH: backend,
    PATH: commands + ':/usr/bin:/bin', TEST_ROOT: dir }
  delete env.NEWSRS_BASE_DATA_DIR; delete env.NEWSRS_DATASET_SWITCH_LAUNCHER
  let processHandle = null, browser = null, networkChangeRetries = 0
  const waitFor = async (predicate, message, timeout = 30000) => {
    const end = Date.now() + timeout
    while (Date.now() < end) { if (predicate()) return; await new Promise(done => setTimeout(done, 100)) }
    throw Error(message)
  }
  const launch = () => flatpak
    ? spawn('/usr/bin/flatpak', ['run', '--user', '--branch=prototype', '--sandbox', '--no-session-bus', '--share=network',
        '--nodevice=all', '--nosocket=wayland', '--nosocket=x11', '--nosocket=fallback-x11', '--nosocket=pulseaudio',
        '--filesystem=' + dir + ':rw', '--env=NEWSRS_DATA_DIR=' + join(dir, 'data'), '--env=TEST_ROOT=' + dir,
        '--env=PATH=' + commands + ':/app/bin:/usr/bin', '--env=PYTHONPATH=/app/lib/newsrs/python',
        '--command=python3', 'io.github.LucasHefi.NewsRS', '-m', 'newsrs.desktop_launcher', '--web-dir', '/app/share/newsrs/web'],
      { env, stdio: ['ignore', 'pipe', 'pipe'] })
    : spawn(python, ['-m', 'newsrs.desktop_launcher', '--web-dir', web], { env, stdio: ['ignore', 'pipe', 'pipe'] })
  async function start() {
    rmSync(join(dir, 'stop'), { force: true }); rmSync(join(dir, 'url'), { force: true })
    processHandle = launch(); let errors = ''; processHandle.stderr.on('data', data => { errors += data })
    await waitFor(() => existsSync(join(dir, 'url')) || processHandle.exitCode !== null, 'Desktop start timed out')
    if (processHandle.exitCode !== null) throw Error('Desktop failed: ' + errors.slice(-1500))
    const url = readFileSync(join(dir, 'url'), 'utf8')
    if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(url)) throw Error('Unexpected synthetic address')
    return url
  }
  async function stop() {
    const process = processHandle; if (!process) return
    writeFileSync(join(dir, 'stop'), 'stop')
    await waitFor(() => process.exitCode !== null, 'Desktop stop timed out', 45000)
    if (process.exitCode !== 0) throw Error('Desktop did not exit cleanly: ' + process.exitCode)
    processHandle = null
  }
  async function visit(page, url) {
    for (let attempt = 0; attempt < 3; attempt++) {
      try { await page.goto(url); return }
      catch (error) {
        if (!String(error).includes('ERR_NETWORK_CHANGED') || processHandle?.exitCode !== null || attempt === 2) throw error
        networkChangeRetries++; await new Promise(done => setTimeout(done, 200))
      }
    }
  }
  const openSettings = async page => {
    await page.getByRole('button', { name: 'Nastavení', exact: true }).first().click()
    const panel = page.locator('section').filter({ has: page.getByRole('heading', { name: 'Záloha a obnova' }) })
    await panel.getByText('Právě používaná data:', { exact: false }).waitFor()
    return panel
  }
  async function choose(page, panel, name) {
    page.once('dialog', dialog => dialog.accept())
    const actualName = name === 'Použít při dalším spuštění' ? /^Použít obnovená data .* při dalším spuštění$/ : name
    await panel.getByRole('button', { name: actualName, exact: true }).click()
  }
  try {
    let url = await start()
    browser = await chromium.launch({ headless: true, executablePath: process.argv[arg + 1], args: ['--no-sandbox', '--mute-audio'] })
    const page = await browser.newPage(), second = await browser.newPage()
    for (const tab of [page, second]) {
      await tab.route('**/api/v1/system/metrics', route => route.fulfill({ status: 503, json: { detail: 'synthetic' } }))
      await visit(tab, url)
    }
    let panel = await openSettings(page), other = await openSettings(second)
    assert.equal(await panel.locator('.dataset-path').textContent(), join(dir, 'data'))
    await page.setViewportSize({ width: 390, height: 844 })
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, 'Settings overflow at 390 px')
    await page.setViewportSize({ width: 1280, height: 900 })
    assert.equal((await (await page.request.get(url + '/api/v1/feeds')).json()).length, fixture.original_feed_count)
    page.once('dialog', dialog => dialog.dismiss())
    await panel.getByRole('button', { name: /^Použít obnovená data .* při dalším spuštění$/ }).click()
    assert.equal((await (await page.request.get(url + '/api/v1/backups/selection')).json()).next, '')
    const loseResponse = async route => {
      if (route.request().method() !== 'POST') return route.continue()
      await route.fetch(); await route.abort('failed')
    }
    await page.route('**/api/v1/backups/selection', loseResponse)
    await choose(page, panel, 'Použít při dalším spuštění')
    await panel.getByText('Změna mohla být uložena;', { exact: false }).waitFor()
    await page.unroute('**/api/v1/backups/selection', loseResponse)
    await panel.getByRole('button', { name: 'Obnovit stav výběru' }).click()
    await panel.getByText('Při dalším spuštění:', { exact: false }).waitFor()
    await choose(page, panel, 'Zrušit připravenou změnu')
    await panel.getByText('Další spuštění použije současná data.').waitFor()
    await choose(page, panel, 'Použít při dalším spuštění')
    await panel.getByText('Výběr je připraven pro další spuštění.').waitFor()
    assert.equal((await (await page.request.get(url + '/api/v1/feeds')).json()).length, fixture.original_feed_count)
    await choose(page, panel, 'Zrušit připravenou změnu')
    await panel.getByText('Další spuštění použije současná data.').waitFor()
    assert.equal((await (await page.request.get(url + '/api/v1/backups/selection')).json()).next, '')
    await choose(page, panel, 'Použít při dalším spuštění')
    await panel.getByText('Výběr je připraven pro další spuštění.').waitFor()
    await choose(second, other, 'Použít při dalším spuštění')
    await other.getByText('Výběr mezitím změnilo jiné okno.', { exact: false }).waitFor()
    await other.getByRole('button', { name: 'Obnovit stav výběru' }).click()
    await other.getByText('Při dalším spuštění:', { exact: false }).waitFor()

    const blocked = launch()
    await waitFor(() => blocked.exitCode !== null, 'Second desktop lock check timed out')
    assert.equal(blocked.exitCode, 1)
    assert.equal((await (await page.request.get(url + '/api/v1/feeds')).json()).length, fixture.original_feed_count)
    await second.close(); await stop()

    url = await start(); await visit(page, url); panel = await openSettings(page)
    await panel.getByText('Právě používaná data: Obnovená složka', { exact: false }).waitFor()
    assert.equal(await panel.locator('.dataset-path').textContent(), join(dir, 'data', 'restores', fixture.restore_id))
    assert.equal((await (await page.request.get(url + '/api/v1/feeds')).json()).length, fixture.restored_feed_count)
    await choose(page, panel, 'Při dalším spuštění použít původní data')
    assert.equal((await (await page.request.get(url + '/api/v1/feeds')).json()).length, fixture.restored_feed_count)
    await stop(); url = await start(); await visit(page, url); panel = await openSettings(page)
    assert.equal((await (await page.request.get(url + '/api/v1/feeds')).json()).length, fixture.original_feed_count)

    // Simulate a missing restored DB after scheduling; the fake dialog chooses
    // the explicitly offered recovery to original data, never touching real files.
    await choose(page, panel, 'Použít při dalším spuštění')
    await panel.getByText('Výběr je připraven pro další spuštění.').waitFor()
    unlinkSync(join(dir, 'data', 'restores', fixture.restore_id, 'newsrs.sqlite3'))
    await stop(); url = await start(); await visit(page, url)
    assert(existsSync(join(dir, 'questions')))
    assert.equal((await (await page.request.get(url + '/api/v1/feeds')).json()).length, fixture.original_feed_count)
    const final = await (await page.request.get(url + '/api/v1/backups/selection')).json()
    assert.equal(final.active, ''); assert.equal(final.next, '')
    console.log(JSON.stringify({ ok: true, disposable_data: true, launcher_restarts: true, old_data_preserved: true,
      cancellation_unchanged: true, pending_change_cancelled: true, lost_response_rechecked: true, multiple_windows_fenced: true, common_lock: true, explicit_recovery_to_original: true,
      active_directory_displayed: true, narrow_settings_no_overflow: true, network_change_retries: networkChangeRetries, packaged_backend_and_ui: !!process.env.NEWSRS_TEST_BACKEND_ROOT, packaged_flatpak: flatpak }))
  } finally {
    if (browser) await browser.close()
    if (processHandle) {
      writeFileSync(join(dir, 'stop'), 'stop')
      await waitFor(() => processHandle.exitCode !== null, 'Cleanup timeout', 45000).catch(() => processHandle.kill('SIGKILL'))
    }
    rmSync(dir, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
