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
    await first.getByRole('button', {name:'Upravit prahy'}).click()
    await first.getByLabel('Varování při volném místě pod (MiB)').fill('3072')
    let writes=0, releaseWrite, releaseRefresh, releaseOld, observedOld, observedWrite, firstRefresh=true
    const heldWrite=new Promise(done=>{releaseWrite=done}), heldRefresh=new Promise(done=>{releaseRefresh=done})
    const heldOld=new Promise(done=>{releaseOld=done}), oldReady=new Promise(done=>{observedOld=done})
    const writeReady=new Promise(done=>{observedWrite=done})
    const slowWrite=async route=>{writes++;const response=await route.fetch();observedWrite();await heldWrite;await route.fulfill({response}).catch(()=>{})}
    const slowRefresh=async route=>{
      if(firstRefresh){firstRefresh=false;const response=await route.fetch();observedOld();await heldOld;await route.fulfill({response}).catch(()=>{})}
      else {await heldRefresh;await route.continue().catch(()=>{})}
    }
    await a.route('**/api/v1/alerts',slowRefresh)
    await a.evaluate(()=>window.dispatchEvent(new Event('focus')))
    await oldReady
    await a.route('**/api/v1/alert-thresholds',slowWrite)
    await first.getByRole('button', {name:'Uložit prahy'}).click()
    await writeReady
    await first.getByRole('button', {name:'Zavřít',exact:true}).click()
    assert.equal(await first.isVisible(),false)
    await a.getByRole('button', {name:/^Upozornění:/}).click()
    assert.equal(await first.getByLabel('Varování při volném místě pod (MiB)').inputValue(),'3072')
    await first.getByText('Výsledek uložení není známý.',{exact:false}).waitFor({timeout:15000})
    assert.equal(await first.getByRole('button', {name:'Uložit prahy'}).isDisabled(),true)
    assert.equal(writes,1)
    const savedAfterTimeout=await (await a.request.get(origin+'/api/v1/alert-thresholds')).json()
    assert.equal(savedAfterTimeout.revision,2);assert.equal(savedAfterTimeout.disk_warning_mib,3072)
    await first.getByRole('button', {name:'Zavřít a znovu načíst'}).click()
    await first.getByText('Načítám sledované stavy…').waitFor()
    assert.equal(await first.getByRole('button', {name:'Upravit prahy'}).count(),0)
    releaseWrite();releaseRefresh()
    await a.unroute('**/api/v1/alert-thresholds',slowWrite)
    await first.getByText(/Volné místo pod 3072 MiB/).waitFor()
    releaseOld();await a.unroute('**/api/v1/alerts',slowRefresh)
    await a.waitForTimeout(500)
    assert.equal(await first.getByText(/Volné místo pod 3072 MiB/).isVisible(),true)
    assert.equal(writes,1)
    const snapshot = await a.evaluate(async () => (await fetch('/api/v1/alerts')).json())
    snapshot.issues = snapshot.issues.filter(item => item.key !== 'gpu_temperature')
    snapshot.issues.push({key:'gpu_temperature',severity:'warning',count:1,highest_celsius:72})
    snapshot.checks.gpu = 'available'; snapshot.gpu_observed_at = new Date().toISOString()
    let gpuObserved = new Date().toISOString()
    const gpuRoute = route => route.fulfill({status:200,json:{...snapshot, observed_at:new Date().toISOString(), gpu_observed_at:gpuObserved}})
    await a.route('**/api/v1/alerts', gpuRoute)
    await a.reload(); await a.getByRole('button', {name:/^Upozornění:/}).click()
    await a.getByText('Teplota nejteplejší NVIDIA GPU: 72 °C.', {exact:false}).waitFor()
    // The alert response remains fresh while its GPU sample becomes old.
    await a.evaluate(() => { window.__realNow = Date.now; Date.now = () => window.__realNow() + 16000; window.dispatchEvent(new Event('focus')) })
    await a.getByText('Poslední měření teploty NVIDIA GPU není aktuální; současná teplota není známá.').waitFor()
    assert.equal(await a.getByText('Teplota nejteplejší NVIDIA GPU: 72 °C.', {exact:false}).count(),0)
    assert.match(await a.getByRole('button', {name:/^Upozornění:/}).getAttribute('aria-label'), /teplota GPU není plně dostupná/)
    gpuObserved = new Date().toISOString()
    await a.evaluate(() => { Date.now = window.__realNow; window.dispatchEvent(new Event('focus')) })
    await a.getByText('Teplota nejteplejší NVIDIA GPU: 72 °C.', {exact:false}).waitFor()
    assert.equal(await a.getByText('Poslední měření teploty NVIDIA GPU není aktuální; současná teplota není známá.').count(),0)
    console.log(JSON.stringify({ok:true, real_api:true, synthetic_database:true, settings_saved:true, restart_page_persisted:true, stale_second_tab_rejected:true, timed_out_write_not_retried:true, pending_form_survives_panel_close_and_alert_outage:true, stale_poll_cannot_overwrite_reload:true, lower_gpu_threshold_display_with_simulated_reading:true, stale_gpu_sample_becomes_unknown_and_recovers:true, actual}))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM'); await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit', done); setTimeout(done, 5000) })
    rmSync(dir,{recursive:true,force:true})
  }
}
main().catch(error => {console.error(error); process.exitCode=1})
