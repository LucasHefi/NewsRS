#!/usr/bin/env node
// A host browser against a disposable NewsRS Flatpak with synthetic data only.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')

async function main() {
  let input = ''
  for await (const part of process.stdin) input += part
  const data = JSON.parse(input)
  if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(data.origin) || !data.host.startsWith('/') || !data.plugin.startsWith('/') || !data.chromium.startsWith('/')) throw new Error('Invalid disposable browser configuration')
  const browser = await chromium.launch({ headless: true, executablePath: data.chromium, args: ['--no-sandbox'] })
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
    await page.goto(data.origin)
    await page.getByRole('button', { name: 'Generování', exact: true }).first().click()
    const panel = page.locator('section.panel').filter({ has: page.getByRole('heading', { name: 'VST3 efekty · experiment' }) })
    await panel.getByLabel('Úplná cesta k hostiteli').fill(data.host)
    await panel.getByLabel('Úplná cesta k VST3 balíku').fill(data.plugin)
    await panel.getByLabel('Souhlasím s načtením vybraného nativního efektu.').check()
    await panel.getByRole('button', { name: 'Načíst efekty' }).click()
    const classes = panel.getByLabel('Nalezená třída')
    await classes.waitFor({ timeout: 60000 })
    await classes.selectOption('647370206B31732020202020756E7363')
    await panel.getByRole('button', { name: 'Načíst parametry efektu' }).click()
    const group = panel.locator('details').filter({ hasText: /^Parametry efektu \(/ })
    await group.locator('summary').waitFor({ timeout: 60000 }); await group.locator('summary').click()
    await group.locator('li').filter({ has: page.locator('label', { hasText: 'Input gain' }) }).locator('input[type=range]').fill('0.6')
    await panel.getByLabel('Skladba pro náhled').selectOption(data.track)
    await panel.getByLabel('Délka dozvuku za koncem skladby').selectOption('1')
    await panel.getByLabel('Souhlasím se zpracováním kopie vybrané skladby tímto efektem.').check()
    await panel.getByRole('button', { name: 'Vytvořit náhled' }).click()
    await panel.getByRole('link', { name: 'Uložit náhled WAV' }).waitFor({ timeout: 60000 })
    await panel.getByLabel('Souhlasím s novým zpracováním a uložením kopie do knihovny.').check()
    await panel.getByRole('button', { name: 'Uložit upravenou kopii do knihovny' }).click()
    await panel.getByText('Kopie je uložená v knihovně.', { exact: false }).waitFor({ timeout: 60000 })
    const tracks = await (await fetch(data.origin + '/api/v1/tracks')).json()
    const copy = tracks.find(track => track.vst3_derivation?.parameters?.some(p => p.id === 536350147 && p.value === 0.6))
    assert.equal(copy?.status, 'draft')
    assert.equal(copy.vst3_derivation.tail_seconds, 1)
    const snapshots = page.locator('section.panel').filter({ has: page.getByRole('heading', { name: 'Dočasné VST3 kopie' }) })
    await snapshots.getByRole('button', { name: 'Zkontrolovat dočasné kopie' }).click()
    const remove = snapshots.getByRole('button', { name: 'Odstranit dočasnou kopii' })
    await remove.waitFor({ timeout: 30000 })
    page.once('dialog', dialog => dialog.accept())
    await remove.click()
    await snapshots.getByText('Dočasná kopie byla odstraněna.').waitFor({ timeout: 30000 })
    assert.equal(await remove.count(), 0)
    console.log(JSON.stringify({ ok: true, browser_scan: true, parameter_changed: true, preview_created: true,
      draft_saved: true, tail_seconds: 1, real_effect: true, synthetic_track: true, crash_snapshot_removed_in_ui: true }))
  } finally { await browser.close() }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
