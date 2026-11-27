#!/usr/bin/env node
// Real UI with a disposable backend and an intentionally unchanged catalog.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const index = process.argv.indexOf('--chromium')
  const chrome = process.argv[index + 1]
  if (!process.argv.includes('--run-disposable-browser') || index < 0 || !chrome?.startsWith('/')) throw Error('Disposable browser and absolute Chromium path required')
  const root = resolve(__dirname, '../..')
  const dir = mkdtempSync(join(tmpdir(), 'newsrs-model-poll-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'model_partial_recovery_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const origin = await new Promise((ok, fail) => {
      let out = ''
      const timer = setTimeout(() => fail(Error('Server timeout')), 30000)
      server.stdout.on('data', data => { out += data; const line = out.split('\n')[0]; if (line.startsWith('http://127.0.0.1:')) { clearTimeout(timer); ok(line) } })
      server.stderr.on('data', data => process.stderr.write(data))
      server.on('exit', code => { clearTimeout(timer); fail(Error('Server exited ' + code)) })
    })
    browser = await chromium.launch({ headless: true, executablePath: chrome, args: ['--no-sandbox', '--mute-audio'] })
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
    let catalog, override, polls = 0
    await page.route('**/api/v1/models', async route => {
      if (!catalog) catalog = await (await route.fetch()).json()
      polls++
      await route.fulfill({ json: override ?? catalog })
    })
    await page.goto(origin)
    await page.getByRole('button', { name: 'Nastavení', exact: true }).click()
    await page.getByRole('button', { name: 'Tvorba a modely', exact: true }).click()
    await page.getByRole('button', { name: 'Modely a místní engine', exact: true }).click()
    const panel = page.locator('section').filter({ has: page.getByRole('heading', { name: 'YuE2 3B' }) })
    const checkbox = panel.getByLabel('Seznámil/a jsem se s podmínkami této konkrétní verze modelu.')
    await checkbox.waitFor()
    await checkbox.check()
    await panel.getByText('Informace o variantách', { exact: true }).click()
    await checkbox.focus()
    await page.evaluate(() => {
      const panel = document.querySelector('#model-yue').closest('section')
      window.modelPollMutations = []
      window.modelPollObserver = new MutationObserver(records => window.modelPollMutations.push(...records.map(record => ({ type: record.type, name: record.attributeName, target: record.target.outerHTML?.slice(0, 180), old: record.oldValue }))))
      window.modelPollObserver.observe(panel, { subtree: true, childList: true, attributes: true, characterData: true, attributeOldValue: true })
    })
    const beforeMarkup = await panel.evaluate(element => element.outerHTML)
    const baseline = polls
    // The counter lives in Node because it counts actual intercepted responses.
    const deadline = Date.now() + 16000
    while (polls < baseline + 5 && Date.now() < deadline) await new Promise(done => setTimeout(done, 100))
    assert(polls >= baseline + 5, `Expected five polls, received ${polls - baseline}`)
    assert.equal(await checkbox.isChecked(), true)
    assert.equal(await checkbox.evaluate(element => element === document.activeElement), true)
    assert.equal(await panel.locator('.model-variant-note').evaluate(element => element.open), true)
    assert.equal(await panel.evaluate(element => element.outerHTML), beforeMarkup)
    const mutations = await page.evaluate(() => window.modelPollMutations)
    assert.deepEqual(mutations.filter(item => !(item.type === 'attributes' && ['name', 'type'].includes(item.name) && item.target === '<input type="checkbox">')), [])
    await page.evaluate(() => { Object.defineProperty(document, 'hidden', { configurable: true, value: true }); document.dispatchEvent(new Event('visibilitychange')) })
    const hiddenCount = polls
    await page.waitForTimeout(3000)
    assert.equal(polls, hiddenCount, 'Hidden page should not poll')
    await page.evaluate(() => { Object.defineProperty(document, 'hidden', { configurable: true, value: false }); document.dispatchEvent(new Event('visibilitychange')) })
    const resumeDeadline = Date.now() + 4000
    while (polls === hiddenCount && Date.now() < resumeDeadline) await new Promise(done => setTimeout(done, 100))
    assert(polls > hiddenCount, 'Page should refresh on return')
    const variant = catalog.variants[0]
    override = structuredClone(catalog)
    Object.assign(override.download, { running: true, external: false, state: 'downloading', bytes: 4, file: variant.name, model: variant.model, operation: 'download', error: null })
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
    const bar = panel.locator('#model-file-progress')
    await bar.waitFor()
    assert.equal(await bar.getAttribute('value'), '4')
    assert.equal(await bar.getAttribute('max'), String(variant.expected_size_bytes))
    assert.equal(await bar.getAttribute('aria-hidden'), 'true')
    await panel.getByText('4 B z 24 B', { exact: false }).waitFor()
    const phase = panel.locator('.model-phase-status').filter({ hasText: 'Stahuji' })
    assert(!(await phase.innerText()).includes('4 B'), 'Live phase must not contain a changing byte count')
    await bar.evaluate(element => { window.originalModelProgress = element })
    override.download.bytes = 8
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
    await page.waitForFunction(() => document.querySelector('#model-file-progress')?.getAttribute('value') === '8')
    assert(await bar.evaluate(element => element === window.originalModelProgress), 'Same file and phase retain the progress element')
    assert(!(await phase.innerText()).includes('8 B'))
    override.download.state = 'verifying'
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
    await panel.locator('.model-phase-status').filter({ hasText: 'Ověřuji soubor' }).waitFor()
    await bar.waitFor({ state: 'detached' })
    override.download.state = 'downloading'; override.download.bytes = 2
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
    await bar.waitFor()
    assert.equal(await bar.getAttribute('value'), '2')
    assert.equal(await bar.evaluate(element => element === window.originalModelProgress), false, 'A new phase starts a fresh progress element')
    override = null
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
    await bar.waitFor({ state: 'detached' })
    let releaseAck, ackRequests = 0
    await page.route('**/api/v1/models/acknowledgment', async route => {
      ackRequests++
      const response = await route.fetch()
      await new Promise(resolve => { releaseAck = resolve })
      await route.fulfill({ response })
    })
    const save = panel.getByRole('button', { name: 'Uložit potvrzení' })
    await save.click()
    await panel.getByRole('status').filter({ hasText: 'Ukládám potvrzení…' }).waitFor()
    for (let i = 0; !releaseAck && i < 100; i++) await new Promise(resolve => setTimeout(resolve, 20))
    assert(releaseAck); await save.evaluate(element => element.click()); assert.equal(ackRequests, 1)
    releaseAck()
    await panel.getByRole('status').filter({ hasText: 'Potvrzení bylo uloženo' }).waitFor()
    console.log('Five unchanged model responses: markup, focus and open details preserved; hidden polling paused and resumed. React rewrites checkbox name/type attributes without changing the final markup.')
    console.log('Model download: byte progress remains outside live phase, same phase retains its element, a new phase resets it.')
    console.log('Delayed save: specific pending and confirmed messages, duplicate submission blocked.')
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM')
    await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit', done); setTimeout(done, 5000) })
    rmSync(dir, { recursive: true, force: true })
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
