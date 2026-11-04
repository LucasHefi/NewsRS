#!/usr/bin/env node
// Exercise source-specific lyric discovery only against disposable synthetic data.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const index = process.argv.indexOf('--chromium')
  const chrome = process.argv[index + 1]
  if (!process.argv.includes('--run-disposable-browser') || index < 0 || !chrome?.startsWith('/')) throw Error('Explicit disposable test and absolute Chromium path required')
  const root = resolve(__dirname, '../..')
  const data = mkdtempSync(join(tmpdir(), 'newsrs-article-lyrics-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'article_picker_server.py'), '--disposable-test-data', data])
  let browser
  try {
    const origin = await new Promise((ok, fail) => {
      let output = ''; const timer = setTimeout(() => fail(Error('Server timeout')), 60000)
      server.stdout.on('data', chunk => { output += chunk; const line = output.split('\n')[0]; if (line.startsWith('http://127.0.0.1:')) { clearTimeout(timer); ok(line) } })
      server.stderr.on('data', chunk => process.stderr.write(chunk))
      server.on('exit', code => { clearTimeout(timer); fail(Error('Server exited ' + code)) })
    })
    browser = await chromium.launch({ headless: true, executablePath: chrome, args: ['--no-sandbox', '--mute-audio'] })
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
    await page.route('**/api/v1/system/metrics', route => route.fulfill({ status: 503, json: { detail: 'synthetic' } }))
    await page.goto(origin)
    const request = async (path, method = 'GET', payload = null) => await page.evaluate(async ({ path, method, payload }) => {
      const response = await fetch(path, { method, headers: payload ? { 'Content-Type': 'application/json' } : {}, body: payload ? JSON.stringify(payload) : undefined })
      if (!response.ok) throw Error('Synthetic request failed: ' + response.status)
      return await response.json()
    }, { path, method, payload })
    const first = (await request('/api/v1/articles?decision=selected&current_only=true&q=Archiv%20A%20starsi'))[0]
    const second = (await request('/api/v1/articles?decision=selected&current_only=true&q=Archiv%20B%20druhy'))[0]
    assert(first && second)
    const source = article => ({ article_id: article.id, article_revision_id: article.current_revision_id })
    await request('/api/v1/lyrics', 'POST', { ...source(first), title: 'Jen první zpráva', body: 'Sloka' })

    await page.getByRole('button', { name: 'Zprávy', exact: true }).first().click()
    const search = page.getByLabel('Hledat ve zprávách'); await search.fill('Archiv B druhy'); await search.press('Enter')
    await page.getByRole('button', { name: 'Vytvořit text ke zprávě Archiv B druhy zdroj' }).click()
    await page.getByRole('link', { name: 'Zobrazit texty k této zprávě' }).click()
    const lyrics = page.locator('#lyrics-list')
    const filter = lyrics.getByLabel('Jen texty k předané zprávě')
    assert.equal(await filter.isChecked(), true)
    await lyrics.getByText('K této zprávě zatím nejsou uložené žádné texty.').waitFor()
    await request('/api/v1/lyrics', 'POST', { ...source(first), title: 'Dva zdroje', body: 'Sloka', additional_sources: [source(second)] })
    const manual = page.locator('section.panel').filter({ has: page.getByRole('heading', { name: 'Ručně napsat text' }) })
    await manual.getByRole('button', { name: 'Obnovit', exact: true }).click()
    await lyrics.getByText('Dva zdroje', { exact: true }).waitFor()
    assert.equal(await lyrics.getByText('Jen první zpráva', { exact: true }).count(), 0)
    await filter.uncheck()
    await lyrics.getByText('Jen první zpráva', { exact: true }).waitFor()
    await filter.check()
    await lyrics.getByText('Dva zdroje', { exact: true }).waitFor()
    assert.equal(await lyrics.getByText('Jen první zpráva', { exact: true }).count(), 0)

    const fail = route => route.fulfill({ status: 503, json: { detail: 'synthetic failure' } })
    await page.route('**/api/v1/lyrics?*source_article_id=*', fail)
    await manual.getByRole('button', { name: 'Obnovit', exact: true }).click()
    await lyrics.getByText('Seznam textů není dostupný.').waitFor()
    assert.equal(await lyrics.getByText('Dva zdroje', { exact: true }).count(), 0)
    await page.unroute('**/api/v1/lyrics?*source_article_id=*', fail)
    await manual.getByRole('button', { name: 'Obnovit', exact: true }).click()
    await lyrics.getByText('Dva zdroje', { exact: true }).waitFor()
    await request('/__synthetic_test__/revise/' + encodeURIComponent(second.id), 'POST')
    await manual.getByRole('button', { name: 'Obnovit', exact: true }).click()
    await lyrics.getByText('Některý zdroj se změnil nebo již není vybraný.', { exact: false }).waitFor()
    await lyrics.getByText('Dva zdroje', { exact: true }).waitFor()
    console.log(JSON.stringify({ ok: true, synthetic_only: true, empty_and_related_source: true, all_sources_toggle: true, failure_clears_stale_results: true, historic_source_visible_and_warned: true, packaged_backend_and_ui: !!process.env.NEWSRS_TEST_BACKEND_ROOT }))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM')
    await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit', done); setTimeout(done, 5000) })
    rmSync(data, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
