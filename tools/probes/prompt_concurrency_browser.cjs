#!/usr/bin/env node
// Exercise conflicting prompt edits against an isolated database and browser.
const { chromium } = require('playwright')
const { spawn, execFileSync } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const index = process.argv.indexOf('--chromium')
  if (!process.argv.includes('--run-disposable-browser') || index < 0 || !process.argv[index + 1]?.startsWith('/')) throw new Error('Explicit disposable browser and absolute Chromium path required')
  const root = resolve(__dirname, '../..')
  const directory = mkdtempSync(join(tmpdir(), 'newsrs-prompt-concurrency-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'feed_selection_server.py'), '--disposable-test-data', directory])
  let browser
  try {
    const origin = await new Promise((done, fail) => {
      let text = ''; const timer = setTimeout(() => fail(new Error('Server timeout')), 60000)
      server.stdout.on('data', chunk => { text += chunk; const line = text.split('\n')[0]; if (line.startsWith('http://127.0.0.1:')) { clearTimeout(timer); done(line) } })
      server.stderr.on('data', data => process.stderr.write(data))
      server.on('exit', code => { clearTimeout(timer); fail(new Error('Server exit ' + code)) })
    })
    const created = await fetch(origin + '/api/v1/prompts', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: 'Původní prompt', instruction: 'Fiktivní pokyny' }) })
    assert.equal(created.status, 201); const prompt = await created.json()
    browser = await chromium.launch({ headless: true, executablePath: process.argv[index + 1], args: ['--no-sandbox'] })
    const page = await browser.newPage({ viewport: { width: 1920, height: 1080 } })
    await page.goto(origin)
    await page.getByRole('button', { name: 'Texty', exact: true }).click()
    const item = page.locator('.article-list > li').filter({ hasText: 'Fiktivní pokyny' })
    await item.getByRole('button', { name: 'Přejmenovat' }).click()
    const field = item.getByLabel('Název promptu')
    await field.fill('Rozepsaná změna')
    const other = await fetch(origin + '/api/v1/prompts/' + prompt.id, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: 'Změna z druhého okna', expected_name: 'Původní prompt' }) })
    assert.equal(other.status, 200)
    await item.getByRole('button', { name: 'Uložit název' }).click()
    await page.getByRole('alert').filter({ hasText: 'Prompt se mezitím změnil.' }).waitFor()
    assert.equal(await field.inputValue(), 'Rozepsaná změna')
    const saved = await (await fetch(origin + '/api/v1/prompts')).json()
    assert.equal(saved[0].name, 'Změna z druhého okna')
    await Promise.all([
      page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/prompts' && response.request().method() === 'GET'),
      page.locator('section').filter({ has: page.getByRole('heading', { name: 'Náhled vstupu' }) }).getByRole('button', { name: 'Obnovit', exact: true }).click(),
    ])
    await field.waitFor()
    assert.equal(await field.inputValue(), 'Rozepsaná změna')
    await item.getByText('Aktuálně uložený název je „Změna z druhého okna“.', { exact: false }).waitFor()
    await item.getByRole('button', { name: 'Použít aktuální název jako základ změny' }).click()
    assert.equal(await field.inputValue(), 'Rozepsaná změna')
    await Promise.all([
      page.waitForResponse(response => response.url().endsWith('/api/v1/prompts/' + prompt.id) && response.request().method() === 'PATCH' && response.status() === 200),
      item.getByRole('button', { name: 'Uložit název' }).click(),
    ])
    assert.equal((await (await fetch(origin + '/api/v1/prompts')).json())[0].name, 'Rozepsaná změna')
    for (let i = 0; i < 55; i++) {
      const result = await fetch(origin + '/api/v1/prompts', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: `A ${String(i).padStart(2, '0')}`, instruction: 'Fiktivní pokyny' }) })
      assert.equal(result.status, 201)
    }
    const extra = await fetch(origin + '/api/v1/prompts', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: 'Žlutý %_', instruction: 'Cílové pokyny' }) })
    const target = await extra.json(); assert.equal(extra.status, 201)
    const searchPanel = page.locator('section').filter({ has: page.getByRole('heading', { name: 'Výběr promptů' }) })
    await searchPanel.getByLabel('Hledat podle názvu', { exact: true }).fill('žLUTÝ %_')
    await searchPanel.getByRole('button', { name: 'Hledat', exact: true }).click()
    const selector = page.getByLabel('Prompt', { exact: true })
    await selector.locator(`option[value="${target.id}"]`).waitFor({ state: 'attached' })
    await selector.selectOption(target.id)
    await searchPanel.getByLabel('Hledat podle názvu', { exact: true }).fill('A ')
    await searchPanel.getByRole('button', { name: 'Hledat', exact: true }).click()
    await page.getByRole('button', { name: 'Další prompty' }).waitFor({ state: 'visible' })
    await selector.locator(`option[value="${target.id}"]`).waitFor({ state: 'detached' })
    assert.equal(await selector.inputValue(), '')
    await page.getByRole('button', { name: 'Další prompty' }).click()
    await page.locator('.article-list > li').getByText('A 54', { exact: true }).waitFor()
    const [download] = await Promise.all([
      page.waitForEvent('download'),
      page.getByRole('button', { name: 'Stáhnout prompty po částech (ZIP)' }).click(),
    ])
    const zipPath = join(directory, 'download.zip'); const partPath = join(directory, 'part.json')
    await download.saveAs(zipPath)
    execFileSync(join(root, '.venv/bin/python'), ['-c', 'import sys,zipfile\nwith zipfile.ZipFile(sys.argv[1]) as z:\n names=z.namelist()\n assert names and names[0]=="newsrs-prompty-0001.json"\n open(sys.argv[2],"wb").write(z.read(names[0]))', zipPath, partPath])
    await page.getByLabel('Soubor NewsRS s prompty').setInputFiles(partPath)
    await page.getByRole('button', { name: 'Zkontrolovat soubor' }).click()
    await page.getByRole('heading', { name: 'Kontrola před importem' }).waitFor()
    await page.getByRole('button', { name: 'Importovat zkontrolované prompty' }).click()
    await page.getByText('Importováno:', { exact: false }).waitFor()
    console.log(JSON.stringify({ ok: true, stale_edit_rejected: true, draft_preserved_after_refresh: true, explicit_rebase_saved: true, search_and_paging: true, selection_cleared: true, split_download_and_import: true, data: 'synthetic' }))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM')
    await new Promise(done => { if (server.exitCode !== null) done(); else server.once('exit', done) })
    rmSync(directory, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
