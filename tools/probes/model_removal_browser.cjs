#!/usr/bin/env node
// Exercise one removal solely against synthetic files in a disposable directory.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync, writeFileSync, readFileSync, existsSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const index = process.argv.indexOf('--chromium')
  if (!process.argv.includes('--run-disposable-browser') || index < 0 || !process.argv[index + 1]?.startsWith('/')) throw new Error('Use --run-disposable-browser --chromium /absolute/path/to/chromium')
  const root = resolve(__dirname, '../..')
  const dir = mkdtempSync(join(tmpdir(), 'newsrs-model-removal-'))
  const server = spawn(process.env.NEWSRS_TEST_PYTHON || join(root, '.venv/bin/python'), [join(__dirname, 'model_removal_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const origin = await new Promise((resolveOrigin, reject) => {
      let output = ''; const timer = setTimeout(() => reject(new Error('Server timeout')), 60000)
      server.stdout.on('data', data => { output += data; const line = output.split('\n')[0]; if (line.startsWith('http://127.0.0.1:')) { clearTimeout(timer); resolveOrigin(line) } })
      server.stderr.on('data', data => process.stderr.write(data))
      server.on('exit', code => { clearTimeout(timer); reject(new Error('Server exit ' + code)) })
    })
    browser = await chromium.launch({ headless: true, executablePath: process.argv[index + 1], args: ['--no-sandbox'] })
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
    let firstCatalog = true
    await page.route('**/api/v1/models', async route => {
      if (firstCatalog) { firstCatalog = false; await new Promise(resolve => setTimeout(resolve, 3200)) }
      return route.continue().catch(() => {})
    })
    await page.goto(origin)
    await page.getByRole('button', { name: 'Modely', exact: true }).click()
    await page.getByText('Načítání modelů trvalo příliš dlouho.', { exact: false }).waitFor()
    await page.getByText('Načítání modelů trvalo příliš dlouho.', { exact: false }).waitFor({ state: 'hidden' })
    await page.getByText('Odhad volného místa v cílovém úložišti modelů:', { exact: false }).waitFor()
    await page.getByText('Odstranit tuto variantu z NewsRS').click()
    const confirmation = page.getByLabel('Chci odstranit uvedenou variantu.')
    const button = page.getByRole('button', { name: 'Odstranit variantu', exact: true })
    assert.equal(await button.isDisabled(), true)
    await confirmation.check()
    assert.equal(await button.isEnabled(), true)
    const folder = join(dir, 'models/yue2-gguf/e630f2b8f6aedf8254c3186438633c1b5eeaf80a')
    const target = join(folder, 'YuE2-3B-Q8_0.gguf')
    writeFileSync(target, 'synthetic replacement')
    await page.getByText('Soubor se změnil; zkontrolujte jej a potvrďte znovu.').waitFor({ timeout: 10000 })
    assert.equal(await button.isDisabled(), true)
    await confirmation.check()
    await button.click()
    await page.getByText('Varianta byla odstraněna z úložiště NewsRS.').waitFor()
    assert.equal(existsSync(target), false)
    assert.equal(readFileSync(join(folder, 'YuE2-3B-Q6_K.gguf'), 'utf8'), 'synthetic other model')
    assert.equal(readFileSync(join(folder, 'YuE2-Vae-F32.gguf'), 'utf8'), 'synthetic shared vae')
    console.log(JSON.stringify({ ok: true, synthetic_files: true, real_backend: true, confirmation_required: true,
      changed_file_requires_reconfirmation: true, selected_variant_removed: true, other_variant_and_vae_preserved: true, slow_initial_catalog_recovers: true,
      packaged_backend_and_ui: Boolean(process.env.NEWSRS_TEST_WEB_ROOT && process.env.NEWSRS_TEST_BACKEND_ROOT) }))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM')
    await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit', done); setTimeout(done, 5000) })
    rmSync(dir, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
