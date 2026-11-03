#!/usr/bin/env node
// Isolated VST3 editor check with an explicitly selected, hash-verified test plugin.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')
const { createHash } = require('node:crypto')

async function main() {
  const value = key => { const n = process.argv.indexOf(key); return n < 0 ? null : process.argv[n + 1] }
  const host = value('--host'), hostSha = value('--host-sha256'), plugin = value('--plugin'), pluginSha = value('--plugin-sha256'), chrome = value('--chromium')
  if (!process.argv.includes('--run-disposable-browser') || !host?.startsWith('/') || !plugin?.startsWith('/') || !chrome?.startsWith('/') || !/^[a-f0-9]{64}$/.test(hostSha || '') || !/^[a-f0-9]{64}$/.test(pluginSha || '')) throw new Error('Expected --run-disposable-browser, absolute --chromium, --host and --plugin paths and their --host-sha256 / --plugin-sha256.')
  const root = resolve(__dirname, '../..'), dir = mkdtempSync(join(tmpdir(), 'newsrs-vst3-ui-'))
  const server = spawn(process.env.NEWSRS_TEST_PYTHON || join(root, '.venv/bin/python'), [join(__dirname, 'vst3_parameters_browser_server.py'), '--disposable-test-data', dir, host, hostSha, plugin, pluginSha])
  let browser
  try {
    const data = await new Promise((resolveData, reject) => {
      let text = ''; const timer = setTimeout(() => reject(new Error('Server timeout')), 60000)
      server.stdout.on('data', chunk => { text += chunk; const line = text.split('\n')[0]; try { const value = JSON.parse(line); if (value.origin?.startsWith('http://127.0.0.1:')) { clearTimeout(timer); resolveData(value) } } catch {} })
      server.stderr.on('data', chunk => process.stderr.write(chunk))
      server.on('exit', code => { clearTimeout(timer); reject(new Error('Server exit ' + code)) })
    })
    browser = await chromium.launch({ headless: true, executablePath: chrome, args: ['--no-sandbox'] })
    async function sourceHash() {
      const response = await fetch(data.origin + '/api/v1/tracks/' + data.track + '/audio')
      if (!response.ok || !response.headers.get('content-type')?.startsWith('audio/wav')) throw new Error('Synthetic source audio unavailable')
      return createHash('sha256').update(Buffer.from(await response.arrayBuffer())).digest('hex')
    }
    const sourceBefore = await sourceHash()
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
    await page.goto(data.origin)
    await page.getByRole('button', { name: 'Generování', exact: true }).first().click()
    const panel = page.locator('section.panel').filter({ has: page.getByRole('heading', { name: 'VST3 efekty · experiment' }) })
    await panel.getByLabel('Úplná cesta k hostiteli').fill(data.host)
    await panel.getByLabel('Úplná cesta k VST3 balíku').fill(data.plugin)
    await panel.getByLabel('Souhlasím s načtením vybraného nativního efektu.').check()
    await panel.getByRole('button', { name: 'Načíst efekty' }).click()
    const classes = panel.getByLabel('Nalezená třída')
    await classes.waitFor({ timeout: 30000 })
    await classes.selectOption('647370206B31732020202020756E7363')
    await panel.getByRole('button', { name: 'Načíst parametry efektu' }).click()
    const group = panel.locator('details').filter({ hasText: /^Parametry efektu \(/ })
    await group.locator('summary').waitFor({ timeout: 30000 }); await group.locator('summary').click()
    const gain = group.locator('li').filter({ has: page.locator('label', { hasText: 'Input gain' }) }).locator('input[type=range]')
    await gain.fill('0.6')
    await panel.getByLabel('Skladba pro náhled').selectOption(data.track)
    await panel.getByLabel('Souhlasím se zpracováním kopie vybrané skladby tímto efektem.').check()
    await panel.getByRole('button', { name: 'Vytvořit náhled' }).click()
    await panel.getByRole('link', { name: 'Uložit náhled WAV' }).waitFor({ timeout: 60000 })
    await gain.fill('0.7')
    assert.equal(await panel.getByRole('link', { name: 'Uložit náhled WAV' }).count(), 0)
    await panel.getByLabel('Souhlasím se zpracováním kopie vybrané skladby tímto efektem.').check()
    await panel.getByRole('button', { name: 'Vytvořit náhled' }).click()
    await panel.getByRole('link', { name: 'Uložit náhled WAV' }).waitFor({ timeout: 60000 })
    await panel.getByLabel('Souhlasím s novým zpracováním a uložením kopie do knihovny.').check()
    await panel.getByRole('button', { name: 'Uložit upravenou kopii do knihovny' }).click()
    await panel.getByText('Kopie je uložená v knihovně.', { exact: false }).waitFor({ timeout: 60000 })
    const tracks = await (await fetch(data.origin + '/api/v1/tracks')).json()
    const copy = tracks.find(track => track.id !== data.track)
    assert.equal(copy.status, 'draft')
    assert.deepEqual(copy.vst3_derivation.parameters, [{ id: 536350147, value: 0.7 }])
    const sourceAfter = await sourceHash()
    assert.equal(sourceBefore, sourceAfter)
    console.log(JSON.stringify({ ok: true, synthetic_track: true, actual_vst3_effect: true, parameter_list_loaded: true, changed_value: .7,
      preview_invalidated_on_change: true, saved_copy_is_draft: true, parameter_provenance_saved: true,
      source_unchanged: true, packaged_backend_and_ui: Boolean(process.env.NEWSRS_TEST_BACKEND_ROOT && process.env.NEWSRS_TEST_WEB_ROOT) }))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM')
    await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit', done); setTimeout(done, 5000) })
    rmSync(dir, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
