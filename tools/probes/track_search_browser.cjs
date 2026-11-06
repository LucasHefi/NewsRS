#!/usr/bin/env node
// Real local API and disposable synthetic library; no model or audio playback.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const index = process.argv.indexOf('--chromium')
  if (!process.argv.includes('--run-disposable-browser') || index < 0 || !process.argv[index + 1]?.startsWith('/')) throw Error('Explicit disposable browser and absolute Chromium path required')
  const root = resolve(__dirname, '../..')
  const originIndex = process.argv.indexOf('--external-synthetic-origin')
  const idIndex = process.argv.indexOf('--expected-track-id')
  const external = originIndex >= 0
  const suppliedOrigin = external ? process.argv[originIndex + 1] : null
  const expectedId = external && idIndex >= 0 ? process.argv[idIndex + 1] : null
  if (external && (!/^http:\/\/127\.0\.0\.1:\d+$/.test(suppliedOrigin) || !/^[a-f0-9-]{36}$/.test(expectedId))) throw Error('Invalid synthetic fixture identity')
  const dir = external ? null : mkdtempSync(join(tmpdir(), 'newsrs-track-search-'))
  const server = external ? null : spawn(process.env.NEWSRS_TEST_PYTHON || join(root, '.venv/bin/python'), [join(__dirname, 'track_search_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const origin = external ? suppliedOrigin : await new Promise((resolveOrigin, reject) => {
      let output = ''; const timer = setTimeout(() => reject(Error('Server timeout')), 60000)
      server.stdout.on('data', data => { output += data; const line = output.split('\n')[0]; if (line.startsWith('http://127.0.0.1:')) { clearTimeout(timer); resolveOrigin(line) } })
      server.stderr.on('data', data => process.stderr.write(data))
      server.on('exit', code => { clearTimeout(timer); reject(Error('Server exit ' + code)) })
    })
    browser = await chromium.launch({ headless: true, executablePath: process.argv[index + 1], args: ['--no-sandbox', '--mute-audio'] })
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
    if (external) {
      const lookup = await page.request.get(origin + '/api/v1/tracks?q=100%25_m%C4%9Bsto&status=draft')
      const items = await lookup.json()
      if (lookup.status() !== 200 || items.length !== 1 || items[0].id !== expectedId || items[0].title !== 'Zvláštní skladba 100%_MĚSTO') throw Error('Synthetic fixture mismatch')
    }
    await page.goto(origin)
    const title = 'Zvláštní skladba 100%_MĚSTO'
    await page.getByRole('button', { name: 'Texty', exact: true }).first().click()
    const lyric = page.locator('#lyrics-list li').filter({ has: page.getByText(title, { exact: true }) })
    await lyric.getByRole('button', { name: 'Vytvořit hudbu z textu ' + title }).click()
    await page.getByText('Schválený text byl předvyplněn.', { exact: false }).waitFor()
    let related = page.locator('#track-library')
    await related.getByText(title, { exact: true }).waitFor()
    assert.equal(await related.getByLabel('Jen skladby z předaného textu').isChecked(), true)
    await page.getByRole('button', { name: 'Texty', exact: true }).first().click()
    await lyric.getByRole('button', { name: 'Zobrazit skladby k textu ' + title }).click()
    related = page.locator('#track-library')
    await related.getByText(title, { exact: true }).waitFor()
    assert.equal(await page.evaluate(() => document.activeElement?.id), 'track-library')
    assert.equal(await related.getByLabel('Jen skladby z předaného textu').isChecked(), true)
    assert.equal(await related.getByText('Píseň', { exact: true }).count(), 0)
    await related.getByLabel('Jen skladby z předaného textu').uncheck()
    await related.getByText('Píseň', { exact: true }).first().waitFor()
    await related.getByLabel('Jen skladby z předaného textu').check()
    await related.getByText(title, { exact: true }).waitFor()
    await related.getByLabel('Název skladby, zprávy, zdroje nebo modelu').fill('neexistující skladba')
    await related.getByRole('button', { name: 'Hledat skladby' }).click()
    await related.getByText('Na této stránce nejsou žádné odpovídající skladby.').waitFor()
    await related.getByRole('button', { name: 'Zrušit filtr' }).click()
    await related.getByText('Píseň', { exact: true }).first().waitFor()
    assert.equal(await related.getByLabel('Jen skladby z předaného textu').isChecked(), false)
    await related.getByLabel('Jen skladby z předaného textu').check()
    await related.getByText(title, { exact: true }).waitFor()
    const failRelated = route => route.fulfill({ status: 503, json: { detail: 'synthetic failure' } })
    await page.route('**/api/v1/tracks?*lyric_document_id=*', failRelated)
    await related.getByText('Knihovnu nyní nelze načíst.').waitFor()
    assert.equal(await related.getByText(title, { exact: true }).count(), 0)
    await page.unroute('**/api/v1/tracks?*lyric_document_id=*', failRelated)
    await related.getByText(title, { exact: true }).waitFor()
    await page.getByRole('button', { name: 'Texty', exact: true }).first().click()
    await page.getByRole('button', { name: 'Generování', exact: true }).first().click()
    const library = page.locator('section.panel').filter({ has: page.getByRole('heading', { name: 'Knihovna skladeb' }) })
    const target = library.locator('li').filter({ has: page.getByText(title, { exact: true }) })
    await library.getByText('Píseň', { exact: true }).first().waitFor()
    assert.equal(await target.count(), 0)
    await library.getByLabel('Název skladby, zprávy, zdroje nebo modelu').fill('100%_město')
    await library.getByLabel('Stav skladby').selectOption('draft')
    await library.getByLabel('Název skladby, zprávy, zdroje nebo modelu').press('Enter')
    await target.waitFor()
    assert.equal(await library.locator('ul.article-list > li').count(), 1)
    let clippingMode='earlier'
    const clippingFixture=async route=>{ try {
      const response=await route.fetch(), items=await response.json()
      const rows=items.map(item=>{
        if(item.title!==title)return item
        const step={artifact_id:item.id,source_artifact_id:item.id,source_decision_sequence:1,class_id:'a'.repeat(32),snapshot_signature:'b'.repeat(64),parameters:[],tail_seconds:0,latency_samples:0,clipped_samples:clippingMode==='last'?7:0,recovered:false}
        return {...item,vst3_derivation:step,vst3_chain:clippingMode==='last'?null:[{...step,clipped_samples:clippingMode==='earlier'?12:0},step]}
      })
      await route.fulfill({response,json:rows})
    } catch(error) { if (!/already handled|Target.*closed|Request.*aborted/i.test(String(error))) throw error } }
    await page.route('**/api/v1/tracks?**',clippingFixture)
    await library.getByRole('button',{name:'Hledat skladby'}).click()
    await target.getByText('Při úpravě VST3 došlo k omezení příliš silného signálu',{exact:false}).waitFor()
    await target.getByText('Původ upravené kopie').click()
    await target.getByText('oříznutých vzorků: 12',{exact:false}).waitFor()
    assert.equal(await target.getByRole('button',{name:'Schválit skladbu '+title}).isEnabled(),true)
    clippingMode='last'
    await library.getByRole('button',{name:'Hledat skladby'}).click()
    await target.getByText('signálu. Skladba může být zkreslená',{exact:false}).waitFor()
    clippingMode='none'
    await library.getByRole('button',{name:'Hledat skladby'}).click()
    await target.getByText('Při úpravě VST3 došlo k omezení příliš silného signálu',{exact:false}).waitFor({state:'hidden'})
    await page.unroute('**/api/v1/tracks?**',clippingFixture)
    const [approved] = await Promise.all([
      page.waitForResponse(r => /\/api\/v1\/tracks\/[0-9a-f-]+\/decisions$/.test(new URL(r.url()).pathname) && r.request().method() === 'POST'),
      target.getByRole('button', { name: 'Schválit skladbu ' + title }).click(),
    ])
    assert.equal(approved.status(), 201)
    await library.getByText('Na této stránce nejsou žádné odpovídající skladby.').waitFor()
    await library.getByLabel('Stav skladby').selectOption('approved')
    await library.getByRole('button', { name: 'Hledat skladby' }).click()
    await target.waitFor()
    const runtimeFailure = route => route.fulfill({ status: 503, json: { detail: 'synthetic runtime outage' } })
    await page.route('**/api/v1/music/runtime', runtimeFailure)
    await page.getByText('Aktuální stav generování se nepodařilo načíst.').waitFor()
    await target.waitFor()
    assert.equal(await target.getByRole('button', { name: 'Přidat skladbu ' + title + ' do playlistu' }).isEnabled(), true)
    await page.unroute('**/api/v1/music/runtime', runtimeFailure)
    await page.getByText('Aktuální stav generování se nepodařilo načíst.').waitFor({ state:'hidden' })
    const slowRuntime = async route => {
      await new Promise(resolve => setTimeout(resolve, 11000))
      await route.abort().catch(() => {})
    }
    await page.route('**/api/v1/music/runtime', slowRuntime)
    await page.getByText('Aktuální stav generování se nepodařilo načíst.').waitFor({ timeout: 20000 })
    await target.waitFor()
    assert.equal(await target.getByRole('button', { name: 'Přidat skladbu ' + title + ' do playlistu' }).isEnabled(), true)
    await page.unroute('**/api/v1/music/runtime', slowRuntime)
    await page.getByText('Aktuální stav generování se nepodařilo načíst.').waitFor({ state:'hidden', timeout:20000 })
    if (process.env.NEWSRS_TEST_SCREENSHOT) {
      if (!/^\/tmp\/newsrs-track-search-[a-z0-9-]+\.png$/.test(process.env.NEWSRS_TEST_SCREENSHOT)) throw Error('Invalid synthetic screenshot path')
      await library.screenshot({ path: process.env.NEWSRS_TEST_SCREENSHOT })
    }
    await page.setViewportSize({ width: 390, height: 844 })
    const fits = await library.locator('form.track-search').evaluate(form => {
      const bounds = form.getBoundingClientRect()
      return [...form.children].every(child => {
        const box = child.getBoundingClientRect()
        return box.left >= bounds.left - 1 && box.right <= bounds.right + 1
      })
    })
    assert(fits, 'Search controls overflow the narrow form')
    await page.route('**/api/v1/tracks?**', route => route.fulfill({ status: 503, json: { detail: 'synthetic failure' } }))
    await library.getByLabel('Název skladby, zprávy, zdroje nebo modelu').fill('jiné hledání')
    await library.getByRole('button', { name: 'Hledat skladby' }).click()
    await library.getByText('Knihovnu nyní nelze načíst.').waitFor()
    assert.equal(await target.count(), 0)
    assert.equal(await page.getByText('Aktuální stav generování se nepodařilo načíst.').count(), 0)
    await page.unroute('**/api/v1/tracks?**')
    await page.getByRole('button', { name: 'Texty', exact: true }).first().click()
    await lyric.getByRole('button', { name: 'Upravit', exact: true }).click()
    await lyric.getByLabel('Název textu').fill('Upravený návrh')
    await lyric.getByRole('button', { name: 'Uložit změny' }).click()
    const editedLyric = page.locator('#lyrics-list li').filter({ has: page.getByText('Upravený návrh', { exact: true }) })
    await editedLyric.getByRole('button', { name: 'Zobrazit skladby k textu Upravený návrh' }).click()
    await page.locator('#track-library').getByText(title, { exact: true }).waitFor()
    await page.locator('#track-library').getByText('Původní skladba, zdroj nebo schválený text se od vytvoření změnily.').waitFor()
    assert.equal(await page.getByText('Text nebo jeho zdroj se změnil či není schválený.', { exact: false }).count(), 0)
    assert.equal(await page.locator('#track-library').getByRole('button', { name: 'Přidat skladbu ' + title + ' do playlistu' }).isDisabled(), true)
    console.log(JSON.stringify({ ok:true, real_api:true, synthetic_data:true, old_track_found:true, literal_unicode_search:true,
      related_tracks_handoff_and_stale_history:true, related_failure_recovery:true, state_change_refiltered:true, narrow_search_controls_fit:true, failure_clears_previous_results:true, library_available_during_runtime_outage:true, slow_runtime_times_out_and_recovers:true, library_failure_does_not_hide_runtime:true, physical_audio_used:false, packaged_flatpak:external }))
  } finally {
    if (browser) await browser.close()
    if (server) {
      server.kill('SIGTERM')
      await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit', done); setTimeout(done, 5000) })
    }
    if (dir) rmSync(dir, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
