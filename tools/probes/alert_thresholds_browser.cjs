#!/usr/bin/env node
// Exercise the real settings UI and API with an isolated disposable database.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')
async function main() {
  const flag = process.argv.indexOf('--run-disposable-browser'), index = process.argv.indexOf('--chromium')
  if (flag < 0 || index < 0 || !process.argv[index + 1]?.startsWith('/')) throw new Error('Use --run-disposable-browser --chromium /absolute/path')
  const root = resolve(__dirname, '../..'), dir = mkdtempSync(join(tmpdir(), 'newsrs-threshold-ui-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'visual_text_layers_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const origin = await new Promise((ok, bad) => {
      let buffer = ''; const timeout = setTimeout(() => bad(Error('server timeout')), 60000)
      server.stdout.on('data', chunk => { buffer += chunk; const line = buffer.split('\n')[0]; if (line.startsWith('http://127.0.0.1:')) { clearTimeout(timeout); ok(line) } })
      server.stderr.on('data', chunk => process.stderr.write(chunk))
      server.on('exit', code => { clearTimeout(timeout); bad(Error('server exited: ' + code)) })
    })
    browser = await chromium.launch({headless:true, executablePath:process.argv[index+1], args:['--no-sandbox']})
    const context = await browser.newContext(), a = await context.newPage(), b = await context.newPage()
    async function open(page) {
      await page.goto(origin); await page.getByRole('button', {name:/^Upozornění:/}).click()
      const panel = page.getByRole('region', {name:'Centrum upozornění'})
      await panel.getByRole('button', {name:'Upravit prahy'}).click()
      return panel
    }
    const first = await open(a), second = await open(b)
    await first.getByLabel('Varování při volném místě pod (MiB)').fill('2048')
    await first.getByLabel('Kritický stav při volném místě pod (MiB)').fill('128')
    await first.getByLabel('Varování při teplotě GPU od (°C)').fill('70')
    await first.getByLabel('Kritický stav při teplotě GPU od (°C)').fill('90')
    await first.getByRole('button', {name:'Uložit prahy'}).click()
    await first.getByText(/Volné místo pod 2048 MiB/).waitFor()
    await second.getByLabel('Varování při volném místě pod (MiB)').fill('4096')
    await second.getByRole('button', {name:'Uložit prahy'}).click()
    await second.getByText('Prahy se mezitím změnily. Načtěte je znovu.').waitFor()
    await second.getByRole('button', {name:'Zavřít a znovu načíst'}).click()
    await second.getByText(/Volné místo pod 2048 MiB/).waitFor()
    await a.reload(); await a.getByRole('button', {name:/^Upozornění:/}).click()
    await a.getByText(/Volné místo pod 2048 MiB/).waitFor()
    const actual = await a.evaluate(async () => (await fetch('/api/v1/alert-thresholds')).json())
    assert.deepEqual(actual,{revision:1,disk_warning_mib:2048,disk_critical_mib:128,gpu_warning_c:70,gpu_critical_c:90})
    const snapshot = await a.evaluate(async () => (await fetch('/api/v1/alerts')).json())
    snapshot.issues = snapshot.issues.filter(item => item.key !== 'gpu_temperature')
    snapshot.issues.push({key:'gpu_temperature',severity:'warning',count:1,highest_celsius:72})
    snapshot.checks.gpu = 'available'; snapshot.gpu_observed_at = new Date().toISOString()
    await a.route('**/api/v1/alerts', route => route.fulfill({status:200,json:snapshot}))
    await a.reload(); await a.getByRole('button', {name:/^Upozornění:/}).click()
    await a.getByText('Teplota nejteplejší NVIDIA GPU: 72 °C.', {exact:false}).waitFor()
    console.log(JSON.stringify({ok:true, real_api:true, synthetic_database:true, settings_saved:true, restart_page_persisted:true, stale_second_tab_rejected:true, lower_gpu_threshold_display_with_simulated_reading:true, actual}))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM'); await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit', done); setTimeout(done, 5000) })
    rmSync(dir,{recursive:true,force:true})
  }
}
main().catch(error => {console.error(error); process.exitCode=1})
