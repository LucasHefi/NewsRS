#!/usr/bin/env node
// Connects only to an explicitly supplied disposable application and OBS relay.
const { chromium } = require('playwright')
const { readFileSync } = require('node:fs')
const assert = require('node:assert/strict')

async function main() {
  const settings = JSON.parse(readFileSync(0, 'utf8'))
  if (!/^http:\/\/127\.0\.0\.1:[0-9]+$/.test(settings.url) || !Number.isInteger(settings.port) || settings.port < 1 || settings.port > 65535 || typeof settings.password !== 'string' || !settings.password || !settings.chromium?.startsWith('/')) throw new Error('Invalid disposable test settings')
  const browser = await chromium.launch({ headless: true, executablePath: settings.chromium, args: ['--no-sandbox'] })
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
    await page.goto(settings.url)
    await page.getByRole('button', { name: 'Stream', exact: true }).first().click()
    const panel = page.locator('section.panel').filter({ has: page.getByRole('heading', { name: 'Stav OBS', exact: true }) })
    await panel.getByLabel('Port WebSocketu OBS').fill(String(settings.port))
    await panel.getByLabel('Heslo WebSocketu OBS').fill('intentionally-wrong-test-password')
    await panel.getByRole('button', { name: 'Zjistit stav jednorázově' }).click()
    await panel.getByRole('alert').getByText('OBS odmítlo přístup.', { exact: false }).waitFor({ timeout: 20000 })
    assert.equal(await panel.getByLabel('Heslo WebSocketu OBS').inputValue(), '')
    await panel.getByLabel('Heslo WebSocketu OBS').fill(settings.password)
    await panel.getByRole('button', { name: 'Zjistit stav jednorázově' }).click()
    await panel.getByRole('heading', { name: 'Údaje z poslední kontroly' }).waitFor({ timeout: 20000 })
    await panel.getByText('Vysílání: neprobíhalo', { exact: false }).waitFor()
    await panel.getByText('OBS 33.0.1', { exact: false }).waitFor()
    if (settings.check_render_stats) {
      await panel.getByText('Aktuální rychlost vykreslování OBS:', { exact: false }).waitFor()
      await panel.getByText('Počítadla OBS:', { exact: false }).waitFor()
      await page.getByRole('button', { name: 'Přehled', exact: true }).first().click()
      const overview = page.locator('aside.stream-panel')
      assert.match(await overview.innerText(), /Vykreslování OBS\s+[0-9,.]+ sn\.\/s/)
      await page.getByRole('button', { name: 'Stream', exact: true }).first().click()
    }
    assert.equal(await panel.getByLabel('Heslo WebSocketu OBS').inputValue(), '')
    await panel.getByLabel('Heslo WebSocketu OBS').fill(settings.password)
    const first = page.waitForResponse(response => response.url() === settings.url + '/api/v1/obs/check' && response.status() === 200, { timeout: 15000 })
    await panel.getByRole('button', { name: 'Spustit sledování' }).click()
    await first
    await panel.getByText('Sledování je zapnuté.', { exact: false }).waitFor({ timeout: 20000 })
    await page.waitForResponse(response => response.url() === settings.url + '/api/v1/obs/check' && response.status() === 200, { timeout: 15000 })
    await panel.getByRole('button', { name: 'Zastavit sledování' }).click()
    assert.equal(await panel.getByRole('heading', { name: 'Údaje z poslední kontroly' }).count(), 0)
    let vstDialogRequested = false, vstSourceSelected = false
    if (settings.vst_dialog) {
      const vst = page.locator('section.panel').filter({ has: page.getByRole('heading', { name: 'VST2 efekty v OBS', exact: true }) })
      await vst.getByLabel('Port OBS pro efekty').fill(String(settings.port))
      await vst.getByLabel('Heslo OBS pro efekty').fill(settings.password)
      await vst.getByRole('button', { name: 'Načíst zdroje OBS' }).click()
      await vst.getByLabel('Vybrat zdroj z OBS').selectOption({ label: 'NewsRS synthetic VST dialog' })
      assert.equal(await vst.getByLabel('Přesný název zdroje v OBS').inputValue(), 'NewsRS synthetic VST dialog')
      vstSourceSelected = true
      await vst.getByRole('button', { name: 'Načíst efekty zdroje' }).click()
      await vst.getByText('Synthetic VST filter', { exact: false }).waitFor({ timeout: 15000 })
      if (settings.load_vst_fixture) await vst.getByText('compressor-stereo.so', { exact: false }).waitFor()
      await vst.getByRole('button', { name: 'Otevřít filtry zdroje v OBS' }).click()
      await vst.getByText('OBS potvrdilo požadavek na otevření filtrů.', { exact: false }).waitFor({ timeout: 15000 })
      assert.equal(await vst.getByLabel('Heslo OBS pro efekty').inputValue(), '')
      assert.equal(await vst.getByRole('button', { name: 'Otevřít filtry zdroje v OBS' }).count(), 0)
      vstDialogRequested = true
    }
    console.log(JSON.stringify({ ok: true, real_flatpak_ui: true, real_isolated_obs: true, wrong_password_rejected: true, one_shot_read: true, repeated_monitoring: true, monitoring_stopped: true, password_field_cleared: true, render_stats_displayed: !!settings.check_render_stats, vst_dialog_requested: vstDialogRequested, vst_source_selected: vstSourceSelected, vst_plugin_listed: !!settings.load_vst_fixture }))
  } finally { await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
