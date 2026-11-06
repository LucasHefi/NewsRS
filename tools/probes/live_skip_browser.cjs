#!/usr/bin/env node
// Disposable browser check with a simulated live-control response; no OBS or music is started.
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
  const dir = mkdtempSync(join(tmpdir(), 'newsrs-live-skip-ui-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'visual_text_layers_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const origin = await new Promise((resolveOrigin, reject) => {
      let output = ''; const timer = setTimeout(() => reject(new Error('Server timeout')), 60000)
      server.stdout.on('data', data => { output += data; const line = output.split('\n')[0]; if (line.startsWith('http://127.0.0.1:')) { clearTimeout(timer); resolveOrigin(line) } })
      server.stderr.on('data', data => process.stderr.write(data))
      server.on('exit', code => { clearTimeout(timer); reject(new Error('Server exit ' + code)) })
    })
    browser = await chromium.launch({ headless: true, executablePath: process.argv[index + 1], args: ['--no-sandbox'] })
    const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
    // Accelerate only the 30-second capability retry; other timers stay real.
    await page.addInitScript(() => {
      const original = window.setInterval
      window.setInterval = (handler, delay, ...args) => original(handler, delay === 30000 ? 1000 : delay, ...args)
    })
    const entry = '00000000-0000-4000-8000-000000000001'
    const otherEntry = '00000000-0000-4000-8000-000000000002'
    let playback = 'a'.repeat(32), outcome = 'accepted', calls = 0, slowBridge = false, capabilityCalls = 0, lastSkipped = otherEntry
    await page.route('**/api/v1/obs/hls-bridge**', async route => {
      const url = new URL(route.request().url()), path = url.pathname
      if (path.endsWith('/capabilities')) {
        capabilityCalls++
        return capabilityCalls === 1 ? route.abort('failed') : route.fulfill({ json: { available:true } })
      }
      if (path.endsWith('/live-status')) return route.fulfill({ json: { state:'ready', phase:'sending', entry_id:entry, skipped:1, last_skipped_entry_id:lastSkipped } })
      if (path.endsWith('/live-control')) return route.fulfill({ json: { state:'playing', entry_id:entry, playback_id:playback, skip_pending:false } })
      if (path.endsWith('/live-skip')) {
        calls++
        assert.equal(route.request().method(), 'POST')
        assert.deepEqual(route.request().postDataJSON(), { playback_id:playback })
        if (outcome === 'uncertain') return route.abort()
        if (outcome === 'slow') {
          await new Promise(resolve => setTimeout(resolve, 10000))
          return route.fulfill({ json: { state:'accepted' } }).catch(() => {})
        }
        return route.fulfill({ json: { state:outcome } })
      }
      if (path === '/api/v1/obs/hls-bridge') {
        if (slowBridge) await new Promise(resolve => setTimeout(resolve, 6500))
        return route.fulfill({ json: { status:'running', port:12345 } }).catch(() => {})
      }
      return route.continue()
    })
    await page.route('**/api/v1/playlist', route => route.fulfill({ json: { entries:[{ id:entry, title:'Zkušební skladba' }] } }))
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
    await page.waitForFunction(() => !document.body.textContent.includes('Dostupnost místního zvukového mostu se nepodařilo ověřit.'), null, { timeout:8000 })
    assert.ok(capabilityCalls >= 2)
    await panel.getByText('Po odpojení a opětovném připojení most zkusí přerušenou skladbu od začátku', { exact:false }).waitFor()
    await panel.getByText('přehrávání jinými přehrávači se do postupu mostu nezapočítává', { exact:false }).waitFor()
    const button = panel.getByRole('button', { name:'Přeskočit aktuální skladbu v průběžném toku' })
    await button.waitFor()
    await page.getByText('Posluchač je připojen; most zpracovává skladbu „Zkušební skladba“.').waitFor()
    await panel.getByText('Některé již mohou být znovu dostupné nebo přehrané.', { exact:false }).waitFor()
    lastSkipped = entry
    await panel.getByText('Most nyní tuto naposledy přeskočenou skladbu znovu zpracovává.', { exact:false }).waitFor({timeout:10000})
    await button.click()
    await panel.getByText('Požadavek na přeskočení byl přijat.', { exact:false }).waitFor()
    assert.equal(calls, 1)
    playback = 'b'.repeat(32); outcome = 'changed'
    await button.waitFor({ state:'visible' })
    await page.waitForFunction(() => [...document.querySelectorAll('button')].some(b => b.textContent === 'Přeskočit aktuální skladbu v průběžném toku' && !b.disabled), null, { timeout:8000 })
    await button.click()
    await panel.getByText('Skladba se mezitím změnila', { exact:false }).waitFor()
    assert.equal(calls, 2)
    playback = 'c'.repeat(32); outcome = 'uncertain'
    await page.waitForFunction(() => [...document.querySelectorAll('button')].some(b => b.textContent === 'Přeskočit aktuální skladbu v průběžném toku' && !b.disabled), null, { timeout:8000 })
    await button.click()
    await panel.getByText('Výsledek požadavku nelze potvrdit.', { exact:false }).waitFor()
    await page.waitForTimeout(250)
    assert.equal(calls, 3)
    playback = 'd'.repeat(32); outcome = 'slow'
    await page.waitForTimeout(5500)
    await page.waitForFunction(() => [...document.querySelectorAll('button')].some(b => b.textContent === 'Přeskočit aktuální skladbu v průběžném toku' && !b.disabled), null, { timeout:8000 })
    await button.click()
    await panel.getByText('Výsledek požadavku nelze potvrdit.', { exact:false }).waitFor({ timeout:10000 })
    assert.equal(calls, 4)
    assert.equal(await panel.getByText('Zpracovávám požadavek…').count(), 0)
    const audioPort = panel.getByLabel('Port zvukového mostu')
    assert.equal(await audioPort.inputValue(), '12345')
    slowBridge = true
    await panel.getByText('Stav místního mostu není dostupný.').waitFor({ timeout:12000 })
    assert.equal(await audioPort.inputValue(), '')
    assert.equal(await button.count(), 0)
    slowBridge = false
    await panel.getByText('Stav místního mostu není dostupný.').waitFor({ state:'hidden', timeout:10000 })
    await page.waitForFunction(() => document.querySelector('#obs-audio-port')?.value === '12345', null, { timeout:5000 })
    await button.waitFor({ timeout:10000 })
    console.log(JSON.stringify({ ok:true, simulated_control:true, actual_ui:true, restored_skipped_explained:true, skip_history_explained:true, reconnect_explained:true, accepted_explained:true, stale_request_explained:true, uncertain_request_not_retried:true, slow_skip_times_out_without_retry:true, slow_bridge_invalidated_and_recovered:true, capability_retry_after_failure:true }))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM')
    await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit', done); setTimeout(done, 5000) })
    rmSync(dir, { recursive:true, force:true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
