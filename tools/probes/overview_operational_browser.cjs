#!/usr/bin/env node
// Exercise operational priorities against a disposable database and synthetic observations.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const index = process.argv.indexOf('--chromium')
  const chrome = index < 0 ? null : process.argv[index + 1]
  if (!process.argv.includes('--run-disposable-browser') || !chrome?.startsWith('/')) throw Error('Explicit disposable browser and Chromium required')
  const root = resolve(__dirname, '../..'), dir = mkdtempSync(join(tmpdir(), 'newsrs-overview-empty-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'overview_empty_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const { url } = await new Promise((resolveUrl, reject) => {
      let output = ''; const timer = setTimeout(() => reject(Error('Server timeout')), 60000)
      server.stdout.on('data', data => { output += data; const line = output.split('\n')[0]; if (line.startsWith('{')) { clearTimeout(timer); resolveUrl(JSON.parse(line)) } })
      server.stderr.on('data', data => process.stderr.write(data))
      server.on('exit', code => { clearTimeout(timer); reject(Error('Server exited ' + code)) })
    })
    browser = await chromium.launch({ headless: true, executablePath: chrome, args: ['--no-sandbox', '--mute-audio'] })
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } })
    let stale = false, unavailable = false, stopped = false
    await page.route('**/api/v1/obs-alert-history?limit=1', route => {
      const time = new Date(Date.now() - (stale ? 60000 : 0)).toISOString()
      return route.fulfill({ json: { enabled: true, revision: 1, state: 'reconnecting', broker_configured: true, last_attempt_at: time, last_success_at: time, next_before: null, events: [] } })
    })
    await page.route('**/api/v1/obs/hls-bridge/live-status', route => route.fulfill(stopped ? { json: { state:'stopped' } } : unavailable ? { status: 503, json: {} } : { json: { state:'ready', phase:'failed', entry_id:null, skipped:0, last_skipped_entry_id:null } }))
    await page.route('**/api/v1/obs/hls-bridge/live-effect-status', route => route.fulfill(unavailable ? { status: 503, json: {} } : { json: { state:'fallback', latency_frames:null, clipped_samples:0 } }))
    await page.goto(url)
    const priority = page.locator('section.overview-priority')
    const obs = priority.locator('li').filter({ hasText:'opětovné připojování' })
    await obs.waitFor()
    assert.match(await obs.innerText(), /Zdroj: sledování OBS na pozadí · poslední kontrola/)
    const effect = priority.locator('li').filter({ hasText:'VST3 efekt selhal' })
    const audio = priority.locator('li').filter({ hasText:'Průběžný zvukový tok hlásí selhání' })
    await effect.waitFor(); await audio.waitFor()
    assert.match(await effect.innerText(), /Zdroj: průběžný VST3 efekt · poslední kontrola/)
    assert.match(await audio.innerText(), /Zdroj: průběžný zvukový tok · poslední kontrola/)
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true)
    const audioButton = audio.getByRole('button', { name:'Otevřít vysílání' })
    await audioButton.focus()
    stopped = true
    await page.evaluate(() => { window.dispatchEvent(new Event('focus')) })
    const retained = priority.locator('li').filter({ hasText:'Průběžný zvukový tok hlásí selhání' })
    await retained.getByText('Stav se změnil nebo jej nelze ověřit. Položka zůstane viditelná do odchodu zaměření.').first().waitFor()
    assert.equal(await retained.getByRole('button',{name:'Otevřít vysílání'}).evaluate(element => element === document.activeElement), true)
    await retained.getByRole('button',{name:'Otevřít vysílání'}).blur()
    await retained.waitFor({state:'hidden'})
    stopped = false
    await page.evaluate(() => { window.dispatchEvent(new Event('focus')) })
    await audio.waitFor()
    const button = obs.getByRole('button', { name:'Otevřít vysílání' })
    await button.focus(); assert.equal(await button.evaluate(element => element === document.activeElement), true)
    stale = true; unavailable = true
    await page.evaluate(() => { window.dispatchEvent(new Event('focus')) })
    await priority.getByText('Stav průběžného VST3 efektu není známý. Zkontrolujte průběžný zvuk a OBS.').waitFor()
    await priority.getByText('Stav průběžného zvukového toku není známý. Zkontrolujte most a OBS.').waitFor()
    assert.match(await priority.locator('li').filter({hasText:'Stav průběžného VST3 efektu není známý'}).innerText(), /čas kontroly není dostupný/)
    await obs.getByText('Stav se změnil nebo jej nelze ověřit. Položka zůstane viditelná do odchodu zaměření.').first().waitFor({timeout:16000})
    assert.equal(await button.evaluate(element => element === document.activeElement), true)
    await button.blur()
    const staleObs=priority.locator('li').filter({hasText:'Sledování OBS na pozadí nemá aktuální kontrolu; stav vysílání není známý.'})
    await staleObs.waitFor({timeout:16000})
    await staleObs.getByRole('button',{name:'Otevřít vysílání'}).focus()
    await page.keyboard.press('Enter')
    await page.getByRole('heading', { name:'Stream a kvalita', exact:true }).waitFor()
    console.log('Operational priorities: synthetic OBS, audio, effect, failure, stale data and keyboard navigation passed')
  } finally {
    if (browser) await browser.close()
    server.kill(); rmSync(dir, { recursive:true, force:true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
