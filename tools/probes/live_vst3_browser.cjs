#!/usr/bin/env node
// Browser-only check: all effect and bridge responses are simulated.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const index = process.argv.indexOf('--chromium')
  if (!process.argv.includes('--run-disposable-browser') || index < 0 || !process.argv[index + 1]?.startsWith('/')) throw new Error('Use --run-disposable-browser --chromium /absolute/path/to/chromium')
  const root = resolve(__dirname, '../..')
  const dir = mkdtempSync(join(tmpdir(), 'newsrs-live-vst3-ui-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'visual_text_layers_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const origin = await new Promise((resolveOrigin, reject) => {
      let output = ''; const timer = setTimeout(() => reject(new Error('Server timeout')), 60000)
      server.stdout.on('data', data => { output += data; const line = output.split('\n')[0]; if (line.startsWith('http://127.0.0.1:')) { clearTimeout(timer); resolveOrigin(line) } })
      server.stderr.on('data', data => process.stderr.write(data))
      server.on('exit', code => { clearTimeout(timer); reject(new Error('Server exit ' + code)) })
    })
    browser = await chromium.launch({ headless:true, executablePath:process.argv[index + 1], args:['--no-sandbox'] })
    const page = await browser.newPage({ viewport:{ width:1280, height:800 } })
    await page.addInitScript(() => {
      const timeout = AbortSignal.timeout.bind(AbortSignal)
      AbortSignal.timeout = ms => timeout(ms === 45000 || ms === 90000 ? 1000 : ms)
    })
    const identifier = '0123456789ABCDEF0123456789ABCDEF', signature = 'a'.repeat(64)
    let running = false, startPayload, bypassed = false, bypassCalls = 0, loseReply = false, resetting = false, fallback = false, failed = false, staleControl = false, stopCalls = 0, parameterFailure = false, slowScan = false, liveCheckFailure = false
    let markSlowScanStarted
    const slowScanStarted = new Promise(resolve => { markSlowScanStarted = resolve })
    const effectSession = 'b'.repeat(32)
    await page.route('**/api/v1/vst3/**', async route => {
      const path = new URL(route.request().url()).pathname
      if (path.endsWith('/live-check')) return liveCheckFailure ? route.fulfill({ status:409, json:{detail:'Zkušební efekt selhal.'} }) : route.fulfill({ json:{ checked:true, frames:512, sample_rate:48000, latency_frames:7 } })
      if (path.endsWith('/scan')) { if (slowScan) { markSlowScanStarted(); await new Promise(resolve => setTimeout(resolve, 2500)) } return route.fulfill({ json:{ classes:[{ class_id:identifier, name:'Testovací efekt', vendor:'Test', version:'1' }], snapshot_signature:signature, compatibility_verified:false } }).catch(() => {}) }
      if (path.endsWith('/parameters')) {
        if (parameterFailure === 'slow') { await new Promise(resolve => setTimeout(resolve, 3000)); return route.fulfill({ json:{} }).catch(() => {}) }
        return parameterFailure ? route.fulfill({ status:503, json:{ detail:'Testovací výpadek parametrů.' } }) : route.fulfill({ json:{ class_id:identifier, snapshot_signature:signature, parameters:[{ id:3, title:'Hlasitost', unit:'', steps:0, editable:true, current:0.5 }] } })
      }
      return route.continue()
    })
    await page.route('**/api/v1/obs/hls-bridge**', async route => {
      const path = new URL(route.request().url()).pathname
      if (path.endsWith('/start')) { startPayload = route.request().postDataJSON(); running = true; return route.fulfill({ json:{ status:'running', port:12345 } }) }
      if (path.endsWith('/stop')) {
        stopCalls++; running = false
        await new Promise(resolve => setTimeout(resolve, 3000))
        return route.fulfill({ json:{ status:'stopped', port:null } }).catch(() => {})
      }
      if (path.endsWith('/live-effect-status')) return route.fulfill({ json:{ state:failed ? 'failed' : fallback ? 'fallback' : resetting ? 'resetting' : 'active', latency_frames:513, clipped_samples:12 } })
      if (path.endsWith('/live-effect-control')) return route.fulfill({ json:!staleControl && (resetting || fallback || failed) ? { state:'inactive' } : { state:'active', session_id:effectSession, bypassed, pending:false } })
      if (path.endsWith('/live-effect-bypass')) {
        bypassCalls++
        const body = route.request().postDataJSON()
        assert.deepEqual(body, { session_id:effectSession, bypassed:!bypassed })
        if (loseReply === 'slow') {
          bypassed = body.bypassed
          await new Promise(resolve => setTimeout(resolve, 10000))
          return route.fulfill({ json:{ state:'accepted' } }).catch(() => {})
        }
        if (loseReply) return route.abort()
        bypassed = body.bypassed
        return route.fulfill({ json:{ state:'accepted' } })
      }
      if (path.endsWith('/live-status')) return route.fulfill({ json:{ state:'ready', phase:failed ? 'failed' : resetting ? 'resetting' : 'waiting', entry_id:null, skipped:0, last_skipped_entry_id:null } })
      if (path === '/api/v1/obs/hls-bridge') return route.fulfill({ json:running ? { status:'running', port:12345 } : { status:'stopped', port:null } })
      return route.continue()
    })
    await page.goto(origin)
    await page.getByRole('button', { name:'Stream', exact:true }).first().click()
    const panel = page.locator('section.panel').filter({ has:page.getByRole('heading', { name:'Obrázky, videa a návrhy scén' }) })
    await panel.getByLabel('Název scény').fill('Zkušební scéna')
    await panel.getByLabel('Médium v knihovně').selectOption({ label:'Testovaci-logo · image/png' })
    await panel.getByRole('button', { name:'Přidat vybrané médium jako vrstvu' }).click()
    await panel.getByRole('button', { name:'Uložit scénu' }).click()
    await panel.getByText('Scéna je uložená v aplikaci. Do OBS se nic nezapsalo.').waitFor()
    await panel.getByLabel('Připravit také vypnutý zvukový zdroj playlistu').check()
    await panel.getByLabel('Druh zvukového zdroje').selectOption('live')
    await panel.getByLabel('Použít VST3 efekt v průběžném toku').check()
    const recovery = panel.getByLabel('Při selhání běžícího efektu pokračovat bez jeho účinku')
    assert.equal(await recovery.isChecked(), false)
    await recovery.check()
    const start = panel.getByRole('button', { name:'Spustit místní most' })
    assert.equal(await start.isEnabled(), false)
    await panel.getByLabel('Úplná cesta k VST3 hostiteli').fill('/tmp/host')
    await panel.getByLabel('Úplná cesta k VST3 balíku').fill('/tmp/effect.vst3')
    slowScan = true
    await panel.getByRole('button', { name:'Načíst vybraný efekt' }).click()
    await slowScanStarted
    await panel.getByText('Načítám efekt…').waitFor()
    await panel.getByLabel('Druh zvukového zdroje').selectOption('hls')
    await panel.getByLabel('Druh zvukového zdroje').selectOption('live')
    await panel.getByLabel('Použít VST3 efekt v průběžném toku').check()
    await panel.getByLabel('Úplná cesta k VST3 hostiteli').fill('/tmp/host')
    await panel.getByLabel('Úplná cesta k VST3 balíku').fill('/tmp/effect.vst3')
    await panel.getByLabel('Při selhání běžícího efektu pokračovat bez jeho účinku').check()
    slowScan = false
    await panel.getByRole('button', { name:'Načíst vybraný efekt' }).click()
    await panel.getByLabel('Třída efektu').selectOption(identifier)
    await panel.getByRole('button', { name:'Načíst parametry' }).click()
    await panel.locator('#live-vst3-param-3').fill('0.25')
    parameterFailure = 'slow'
    await panel.getByRole('button', { name:'Načíst parametry' }).click()
    await panel.getByText('Načítání parametrů trvalo příliš dlouho.', { exact:false }).waitFor()
    assert.equal(await start.isDisabled(), true)
    parameterFailure = true
    await panel.getByRole('button', { name:'Načíst parametry' }).click()
    await panel.getByRole('alert').filter({ hasText:'Před spuštěním toku načtěte údaje znovu.' }).waitFor()
    assert.equal(await start.isDisabled(), true)
    assert.equal(startPayload, undefined)
    parameterFailure = false
    await panel.getByRole('button', { name:'Načíst parametry' }).click()
    await panel.locator('#live-vst3-param-3').fill('0.25')
    liveCheckFailure = true
    await panel.getByRole('button', { name:'Vyzkoušet průběžný efekt' }).click()
    await panel.getByText('Zkušební efekt selhal.', { exact:false }).waitFor()
    assert.equal(await start.isDisabled(), true)
    await panel.locator('#live-vst3-param-3').fill('0.3')
    await panel.getByText('Poslední zkouška neprošla.', { exact:false }).waitFor()
    assert.equal(await start.isDisabled(), true)
    liveCheckFailure = false
    await panel.getByRole('button', { name:'Vyzkoušet průběžný efekt' }).click()
    await panel.getByText('Zkouška jednoho tichého bloku prošla.', { exact:false }).waitFor()
    await panel.locator('#live-vst3-param-3').fill('0.25')
    await panel.getByRole('button', { name:'Vyzkoušet průběžný efekt' }).click()
    await panel.getByText('Zkouška jednoho tichého bloku prošla.', { exact:false }).waitFor()
    await panel.locator('#live-vst3-param-3').fill('0.3')
    assert.equal(await panel.getByText('Zkouška jednoho tichého bloku prošla.', { exact:false }).count(), 0)
    await panel.locator('#live-vst3-param-3').fill('0.25')
    await start.click()
    assert.deepEqual(startPayload.live_vst3, { host_path:'/tmp/host', plugin_path:'/tmp/effect.vst3', class_id:identifier, snapshot_signature:signature, parameters:[{ id:3, value:0.25 }], on_failure:'dry', confirmed:true })
    await panel.getByText('VST3 efekt zpracovává zvuk.', { exact:false }).waitFor()
    await panel.getByText('omezené přebuzené vzorky: 12', { exact:false }).waitFor()
    await panel.getByRole('alert').filter({ hasText:'Výstup VST3 efektu obsahuje omezené přebuzené vzorky' }).waitFor()
    await panel.getByRole('button', { name:'Přehrát bez účinku VST3' }).click()
    await panel.getByText('Požadavek byl přijat.', { exact:false }).waitFor()
    await panel.getByRole('button', { name:'Znovu zapnout účinek VST3' }).waitFor({ timeout:10000 })
    await panel.getByText('Efekt zůstává spuštěný i při poslechu bez jeho účinku', { exact:false }).waitFor()
    assert.equal(bypassCalls, 1)
    await panel.getByRole('button', { name:'Znovu zapnout účinek VST3' }).click()
    assert.equal(bypassCalls, 2)
    resetting = true
    await panel.getByText('Most obnovuje VST3 efekt', { exact:false }).waitFor({ timeout:10000 })
    await panel.getByText('VST3 efekt se znovu připravuje', { exact:false }).waitFor({ timeout:10000 })
    resetting = false
    await panel.getByRole('button', { name:'Přehrát bez účinku VST3' }).waitFor({ timeout:10000 })
    loseReply = true
    await panel.getByRole('button', { name:'Přehrát bez účinku VST3' }).click()
    await panel.getByText('Výsledek nelze potvrdit.', { exact:false }).waitFor()
    await page.waitForTimeout(250)
    assert.equal(bypassCalls, 3)
    loseReply = 'slow'
    const slowBypass = panel.getByRole('button', { name:'Přehrát bez účinku VST3' })
    await slowBypass.waitFor({ timeout:10000 })
    await slowBypass.click()
    await panel.getByText('Výsledek nelze potvrdit.', { exact:false }).waitFor({ timeout:10000 })
    assert.equal(bypassCalls, 4)
    assert.equal(await panel.getByText('Zpracovávám požadavek…').count(), 0)
    staleControl = true; fallback = true
    await panel.getByRole('alert').filter({ hasText:'VST3 efekt selhal. Připojený tok přešel na přímý zvuk' }).waitFor({ timeout:10000 })
    assert.equal(await panel.getByRole('button', { name:'Přehrát bez účinku VST3' }).count(), 0)
    assert.equal(await panel.getByRole('button', { name:'Znovu zapnout účinek VST3' }).count(), 0)
    assert.equal(await panel.getByText('Účinek VST3 je v průběžném toku', { exact:false }).count(), 0)
    failed = true; fallback = false
    await panel.getByRole('alert').filter({ hasText:'VST3 efekt selhal. Tok byl zastaven' }).waitFor({ timeout:10000 })
    await panel.getByText('Průběžný tok skončil chybou.', { exact:false }).waitFor({ timeout:10000 })
    assert.equal(await panel.getByRole('button', { name:'Přehrát bez účinku VST3' }).count(), 0)
    assert.equal(await panel.getByRole('button', { name:'Znovu zapnout účinek VST3' }).count(), 0)
    await panel.getByRole('button', { name:'Ukončit místní most' }).click()
    await panel.getByText('Výsledek příkazu není známý.', { exact:false }).waitFor({ timeout:4000 })
    await panel.getByText('Most není spuštěný.', { exact:true }).waitFor({ timeout:10000 })
    assert.equal(stopCalls, 1)
    console.log(JSON.stringify({ ok:true, actual_ui:true, simulated_effect_and_bridge:true, explicit_selection:true, parameter_forwarded:true, latency_and_clipping_shown:true, reset_status_shown:true, bypass_commands_bound_to_session:true, uncertain_result_not_retried:true, slow_bypass_times_out_without_retry:true, slow_stop_unknown_then_reconciled:true, stop_timeout_accelerated:true, fallback_opt_in_default_off:true, fallback_alert_shown:true, stale_control_hidden_on_failure:true, failed_stream_alert_shown:true }))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM')
    await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit', done); setTimeout(done, 5000) })
    rmSync(dir, { recursive:true, force:true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
