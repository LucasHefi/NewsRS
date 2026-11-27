#!/usr/bin/env node
// Exercise initial failure, recovery and stale library data on an isolated server.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  if (!process.argv.includes('--run-disposable-browser')) throw Error('Disposable browser required')
  const root = resolve(__dirname, '../..')
  const dir = mkdtempSync(join(tmpdir(), 'newsrs-yue-progress-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'visual_text_layers_server.py'), '--disposable-test-data', dir])
  const stopped = new Promise(done => server.once('exit', done))
  let browser
  try {
    const origin = await new Promise((ready, reject) => {
      let output = ''; const timer = setTimeout(() => reject(Error('Fixture timed out')), 60000)
      server.stdout.on('data', data => { output += data; const line = output.split('\n')[0]; if (line.startsWith('http://127.0.0.1:')) { clearTimeout(timer); ready(line) } })
      server.stderr.on('data', data => process.stderr.write(data))
      server.once('exit', code => { clearTimeout(timer); reject(Error(`Fixture exited ${code}`)) })
    })
    browser = await chromium.launch({ headless: true, executablePath: '/usr/bin/google-chrome', args: ['--no-sandbox', '--mute-audio'] })
    const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
    let available = false
    await page.route('**/api/v1/tracks?**', route => available ? route.fulfill({ json: [] }) : route.fulfill({ status: 503, json: { detail: 'Synthetic outage' } }))
    await page.route('**/api/v1/music/jobs?**', route => available ? route.fulfill({ json: [] }) : route.fulfill({ status: 503, json: { detail: 'Synthetic outage' } }))
    await page.goto(origin)
    await page.getByRole('button', { name: 'Tvorba', exact: true }).click()
    await page.getByText('Ruční tvorba a fronta generování', { exact: true }).click()
    await page.getByRole('button', { name: 'Generování a skladby', exact: true }).click()
    const error = page.getByRole('alert').filter({ hasText: 'Knihovnu nyní nelze ověřit.' })
    const queueError = page.getByRole('alert').filter({ hasText: 'Frontu úloh nelze ověřit.' })
    await error.waitFor()
    await queueError.waitFor()
    assert(!(await error.innerText()).includes('Poslední úspěšná aktualizace'))
    assert(!(await queueError.innerText()).includes('Poslední úspěšná aktualizace'))
    assert.equal(await page.getByText('Na této stránce nejsou žádné odpovídající skladby.').count(), 0)
    assert.equal(await page.getByText('Na této stránce nejsou žádné úlohy.').count(), 0)
    available = true
    const reload = page.getByRole('button', { name: 'Obnovit', exact: true }).first()
    await reload.click()
    await page.getByText('Na této stránce nejsou žádné odpovídající skladby.').waitFor()
    await page.getByText('Na této stránce nejsou žádné úlohy.').waitFor()
    available = false
    await reload.click()
    await error.waitFor()
    await queueError.waitFor()
    assert.match(await error.innerText(), /Poslední úspěšná aktualizace \d{1,2}:\d{2}/)
    assert.match(await queueError.innerText(), /Poslední úspěšná aktualizace \d{1,2}:\d{2}/)
    assert((await error.innerText()).includes('jinému výběru'))
    assert.equal(await page.getByText('Na této stránce nejsou žádné odpovídající skladby.').count(), 0)
    assert.equal(await page.getByText('Na této stránce nejsou žádné úlohy.').count(), 0)
    console.log(JSON.stringify({ initialFailure: 'ok', recovery: 'ok', staleTimestamp: 'ok', noFalseEmptyState: 'ok', libraryAndQueue: true }))
  } finally {
    await browser?.close()
    server.kill('SIGTERM'); await stopped
    rmSync(dir, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
