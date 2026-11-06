#!/usr/bin/env node
// Exercise registration, generation and revocation with disposable data only.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync, mkdirSync, cpSync, existsSync, readFileSync, writeFileSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const index = process.argv.indexOf('--chromium')
  if (!process.argv.includes('--run-disposable-browser') || index < 0 || !process.argv[index + 1]?.startsWith('/')) throw Error('Explicit disposable browser and absolute Chromium path required')
  const root = resolve(__dirname, '../..'), tmp = mkdtempSync(join(tmpdir(), 'newsrs-plugin-ui-'))
  const data = join(tmp, 'data'), plugins = join(tmp, 'plugins')
  mkdirSync(data, { mode: 0o700 }); mkdirSync(plugins, { mode: 0o700 })
  for (const name of ['text-template', 'text-summary']) cpSync(join(root, 'examples/plugins', name), join(plugins, name), { recursive: true })
  const manifest = join(plugins, 'text-template', 'manifest.json')
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'plugin_catalog_browser_server.py'), '--disposable-test-data', data, plugins],
    { env: { ...process.env, NEWSRS_TEST_MANUAL_PLUGIN_REGISTRY: '1' } })
  let browser
  try {
    const origin = await new Promise((ok, bad) => {
      let output = ''; const timer = setTimeout(() => bad(Error('Server timeout')), 60000)
      server.stdout.on('data', chunk => { output += chunk; const line = output.split('\n')[0]; if (line.startsWith('http://127.0.0.1:')) { clearTimeout(timer); ok(line) } })
      server.stderr.on('data', chunk => process.stderr.write(chunk)); server.on('exit', code => { clearTimeout(timer); bad(Error('Server exited ' + code)) })
    })
    browser = await chromium.launch({ headless: true, executablePath: process.argv[index + 1], args: ['--no-sandbox', '--mute-audio'] })
    const page = await browser.newPage(), other = await browser.newPage()
    for (const tab of [page, other]) await tab.route('**/api/v1/system/metrics', route => route.fulfill({ status: 503, json: { detail: 'synthetic' } }))
    async function settings(tab) {
      await tab.goto(origin); await tab.getByRole('button', { name: 'Nastavení', exact: true }).first().click()
      const panel = tab.locator('section').filter({ has: tab.getByRole('heading', { name: 'Textové pluginy', exact: true }) })
      await panel.getByText('Zatím nejsou ručně přidané žádné pluginy.').waitFor()
      return panel
    }
    const panel = await settings(page), stale = await settings(other)
    await page.setViewportSize({ width: 390, height: 844 })
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
    await page.setViewportSize({ width: 1280, height: 900 })
    async function inspect(p) {
      await p.getByLabel('Úplná cesta k manifestu pluginu').fill(manifest)
      await p.getByRole('button', { name: 'Zkontrolovat plugin' }).click()
      await p.getByText('Požadované oprávnění: vybrané zprávy a prompt.', { exact: false }).waitFor()
      assert.equal(await p.getByRole('button', { name: 'Přidat plugin' }).isDisabled(), true)
      await p.getByLabel('Důvěřuji tomuto pluginu a rozumím požadovanému přístupu.').check()
    }
    await inspect(panel); await inspect(stale)
    await panel.getByRole('button', { name: 'Přidat plugin' }).click()
    await panel.getByText('Plugin byl přidán.', { exact: false }).waitFor()
    page.once('dialog', dialog => dialog.accept())
    await panel.getByRole('button', { name: 'Vypnout plugin newsrs-text-template' }).click()
    await panel.getByText('Plugin byl vypnut.', { exact: false }).waitFor()
    assert.deepEqual((await page.evaluate(async () => (await fetch('/api/v1/lyric-generations/plugins')).json())).plugins, [])
    assert.equal((await page.evaluate(async () => (await fetch('/api/v1/text-plugin-registry')).json())).plugins[0].enabled, false)
    page.once('dialog', dialog => dialog.accept())
    await panel.getByRole('button', { name: 'Zapnout plugin newsrs-text-template' }).click()
    await panel.getByText('Plugin byl zapnut.', { exact: false }).waitFor()
    assert.equal((await page.evaluate(async () => (await fetch('/api/v1/lyric-generations/plugins')).json())).plugins[0].plugin_id, 'newsrs-text-template')
    await stale.getByRole('button', { name: 'Přidat plugin' }).click()
    await stale.getByText('Seznam pluginů mezitím změnilo jiné okno.', { exact: false }).waitFor()
    await stale.getByRole('button', { name: 'Obnovit seznam pluginů' }).click()
    await stale.getByText('Soubory odpovídají registraci', { exact: false }).waitFor()
    other.once('dialog', dialog => dialog.dismiss())
    await stale.getByRole('button', { name: 'Odebrat plugin newsrs-text-template' }).click()
    assert.equal((await other.evaluate(async () => (await fetch('/api/v1/text-plugin-registry')).json())).plugins.length, 1)
    const revised = JSON.parse(readFileSync(manifest, 'utf8')); revised.version = '2.0.0'
    writeFileSync(manifest, JSON.stringify(revised))
    await panel.getByLabel('Úplná cesta k manifestu pluginu').fill(manifest)
    await panel.getByRole('button', { name: 'Zkontrolovat plugin' }).click()
    await panel.getByText('Dosud registrovaná verze:', { exact: false }).waitFor()
    assert(await panel.getByRole('button', { name: 'Potvrdit změnu pluginu' }).isDisabled())
    await panel.getByLabel('Důvěřuji tomuto pluginu a rozumím požadovanému přístupu.').check()
    await panel.getByRole('button', { name: 'Potvrdit změnu pluginu' }).click()
    await panel.getByText('Plugin byl aktualizován.', { exact: false }).waitFor()
    assert.equal((await page.evaluate(async () => (await fetch('/api/v1/text-plugin-registry')).json())).plugins[0].version, '2.0.0')
    await stale.getByRole('button', { name: 'Obnovit seznam pluginů' }).click()
    await stale.getByText('Soubory odpovídají registraci', { exact: false }).waitFor()

    await page.reload(); await page.getByRole('button', { name: 'Texty', exact: true }).first().click()
    const generation = page.locator('section').filter({ has: page.getByRole('heading', { name: 'Navrhnout text pomocí AI' }) })
    await generation.getByLabel('Poskytovatel', { exact: true }).selectOption('plugin')
    await generation.getByLabel('Vybraný plugin').waitFor()
    await generation.getByLabel('Hlavní potvrzená zpráva').selectOption({ label: 'Fiktivní zdroj: Fiktivni titulek' })
    await generation.getByLabel('Prompt', { exact: true }).selectOption({ label: 'Fiktivní prompt · verze 1' })
    await generation.getByLabel('Název návrhu').fill('Zkušební návrh')
    await generation.getByLabel('Název modelu ve službě').fill('demo-template')
    await generation.getByLabel('Souhlasím s předáním uvedených podkladů zobrazenému pluginu pro tento návrh.').check()
    const [generated] = await Promise.all([
      page.waitForResponse(response => response.url().endsWith('/api/v1/lyric-generations/plugin') && response.request().method() === 'POST'),
      generation.getByRole('button', { name: 'Vytvořit návrh' }).click(),
    ])
    const result = await generated.json()
    if (generated.status() !== 200 || result.status !== 'completed') throw Error('Synthetic generation failed: ' + JSON.stringify({ http: generated.status(), status: result.status, failure_code: result.failure_code, detail: result.detail }))
    await generation.getByText('Návrh je uložený mezi texty písní.').waitFor()
    const lyrics = await page.evaluate(async () => (await fetch('/api/v1/lyrics')).json())
    assert.equal(lyrics.length, 1); assert.equal(lyrics[0].generation.plugin_id, 'newsrs-text-template')

    await other.route('**/api/v1/text-plugin-registry/remove', async route => { await route.fetch(); await route.abort('failed') })
    other.once('dialog', dialog => dialog.accept())
    await stale.getByRole('button', { name: 'Odebrat plugin newsrs-text-template' }).click()
    await stale.getByText('Změna mohla být uložena;', { exact: false }).waitFor()
    await other.unroute('**/api/v1/text-plugin-registry/remove')
    await stale.getByRole('button', { name: 'Obnovit seznam pluginů' }).click()
    await stale.getByText('Zatím nejsou ručně přidané žádné pluginy.').waitFor()
    assert(existsSync(manifest)); assert(existsSync(join(plugins, 'text-template', 'provider.py')))
    const catalog = await other.evaluate(async () => (await fetch('/api/v1/lyric-generations/plugins')).json())
    assert.deepEqual(catalog.plugins, [])
    console.log(JSON.stringify({ ok: true, synthetic_data: true, explicit_registration_consent: true, actual_isolated_generation: true,
      origin_preserved: true, reload_persistence: true, stale_second_tab_rejected: true, removal_cancelled: true, lost_removal_response_rechecked: true,
      confirmed_update: true, original_files_preserved: true, narrow_settings_no_overflow: true, packaged_backend_and_ui: !!process.env.NEWSRS_TEST_BACKEND_ROOT }))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM')
    await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit', done); setTimeout(done, 5000) })
    rmSync(tmp, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
