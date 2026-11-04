#!/usr/bin/env node
// Exercise the real UI against synthetic RSS and a disposable database.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const flag = process.argv.indexOf('--run-disposable-browser')
  const chromeIndex = process.argv.indexOf('--chromium')
  if (flag < 0 || chromeIndex < 0 || !process.argv[chromeIndex + 1]?.startsWith('/')) throw new Error('Use --run-disposable-browser --chromium /absolute/path/to/chromium')
  const root = resolve(__dirname, '../..')
  const dir = mkdtempSync(join(tmpdir(), 'newsrs-selection-ui-'))
  const server = spawn(process.env.NEWSRS_TEST_PYTHON || join(root, '.venv/bin/python'), [join(__dirname, 'feed_selection_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const origin = await new Promise((resolveOrigin, reject) => {
      let text = ''
      const timeout = setTimeout(() => reject(new Error('Server timeout')), 60000)
      server.stdout.on('data', data => { text += data; const line = text.split('\n')[0]; if (line.startsWith('http://127.0.0.1:')) { clearTimeout(timeout); resolveOrigin(line) } })
      server.stderr.on('data', data => process.stderr.write(data))
      server.on('exit', code => { clearTimeout(timeout); reject(new Error('Server exit ' + code)) })
    })
    browser = await chromium.launch({ headless: true, executablePath: process.argv[chromeIndex + 1], args: ['--no-sandbox'] })
    const page = await browser.newPage({ viewport: { width: 1920, height: 1080 } })
    await page.goto(origin)
    await page.getByRole('button', { name: 'Zprávy', exact: true }).click()
    await page.getByLabel('Název zdroje', { exact: true }).fill('Testovací zdroj')
    await page.getByLabel('Adresa zdroje', { exact: true }).fill('https://example.org/rss')
    await page.getByRole('button', { name: 'Přidat zdroj' }).click()
    const panel = page.locator('.feed-list li').filter({ hasText: 'Testovací zdroj' })
    await panel.getByText('Automatický výběr zpráv').click()
    const checkbox = panel.getByRole('checkbox', { name: 'Zapnout automatický výběr pro tento zdroj' })
    await checkbox.waitFor()
    assert.equal(await checkbox.isChecked(), false)
    await checkbox.check()
    await panel.getByLabel(/Témata: výrazy/).fill('Česko')
    await panel.getByRole('button', { name: 'Uložit pravidlo' }).click()
    await panel.getByText('Pravidlo je uložené.', { exact: false }).waitFor()
    await panel.getByRole('button', { name: 'Načíst zprávy ze zdroje Testovací zdroj' }).click()
    await page.getByText('z toho vybráno pravidlem: 1', { exact: false }).waitFor()
    const article = page.locator('.article-list li').filter({ hasText: 'Česko a vítr' })
    await article.getByText('Vybráno pravidlem zdroje.').waitFor()
    await article.getByRole('button', { name: 'Historie znění a rozhodnutí' }).click()
    await article.getByText('Vybráno pravidlem č. 1', { exact: false }).waitFor()
    await article.getByRole('button', { name: 'Vybrat', exact: true }).click()
    await article.getByText('Vybráno pravidlem zdroje.').waitFor({ state: 'hidden' })
    await article.getByRole('button', { name: 'Historie znění a rozhodnutí' }).click()
    await article.getByText('Vybráno ručně', { exact: false }).waitFor()
    await article.getByText('Vybráno pravidlem č. 1', { exact: false }).waitFor()
    const articleId = (await (await fetch(origin + '/api/v1/articles')).json())[0].id
    const endpoint = `${origin}/__test-agent/api/v1/articles/${articleId}`
    const contextResponse = await fetch(endpoint + '/decision-context', { headers: { Authorization: 'Bearer ' + 'n'.repeat(43) } })
    assert.equal(contextResponse.status, 200)
    const context = await contextResponse.json()
    const changed = await fetch(endpoint + '/decision', { method: 'POST', headers: { Authorization: 'Bearer ' + 'w'.repeat(43), 'Content-Type': 'application/json' }, body: JSON.stringify({ decision: 'deferred', expected_revision_id: context.revision_id, expected_sequence: context.sequence }) })
    assert.equal(changed.status, 200)
    await page.getByRole('button', { name: 'Přehled', exact: true }).click()
    await page.getByRole('button', { name: 'Zprávy', exact: true }).click()
    const updated = page.locator('.article-list li').filter({ hasText: 'Česko a vítr' })
    await updated.getByText('Rozhodnutí přes agentní API.').waitFor()
    await updated.getByRole('button', { name: 'Historie znění a rozhodnutí' }).click()
    await updated.getByText('Odloženo přes agentní API', { exact: false }).waitFor()
    await updated.getByText('Vybráno pravidlem č. 1', { exact: false }).waitFor()
    await page.getByRole('button', { name: 'Nastavení', exact: true }).click()
    const history = page.locator('section').filter({ has: page.getByRole('heading', { name: 'Historie práce' }) })
    await history.getByRole('button', { name: 'Zobrazit', exact: true }).click()
    await history.getByText('Zpráva odložena přes agentní API', { exact: false }).waitFor()
    await history.getByText('Zpráva vybrána pravidlem', { exact: false }).waitFor()
    console.log('PASS: opt-in, matching, agent decision, and provenance in the browser')
  } finally {
    if (browser) await browser.close()
    if (server.exitCode === null && server.signalCode === null) {
      const stopped = new Promise(resolveDone => server.once('exit', resolveDone))
      server.kill('SIGTERM')
      await stopped
    }
    rmSync(dir, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
