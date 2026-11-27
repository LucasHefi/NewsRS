#!/usr/bin/env node
// Disposable RSS fixture: preserve the last verified list on connection loss.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const i = process.argv.indexOf('--chromium')
  if (!process.argv.includes('--run-disposable-browser') || i < 0 || !process.argv[i + 1]?.startsWith('/')) throw Error('Disposable browser and absolute Chromium required')
  const root = resolve(__dirname, '../..'), dir = mkdtempSync(join(tmpdir(), 'newsrs-rss-visibility-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'feed_selection_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const origin = await new Promise((done, fail) => {
      let output = ''
      const timeout = setTimeout(() => fail(Error('Fixture timed out')), 60000)
      server.stdout.on('data', chunk => { output += chunk; const first = output.split('\n')[0]; if (first.startsWith('http://127.0.0.1:')) { clearTimeout(timeout); done(first) } })
      server.stderr.on('data', chunk => process.stderr.write(chunk))
      server.on('exit', code => { clearTimeout(timeout); fail(Error('Fixture exited: ' + code)) })
    })
    const created = await fetch(origin + '/api/v1/feeds', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({title:'Testovací zdroj',url:'https://example.org/rss'}) })
    assert.equal(created.status, 201)
    const feed = await created.json()
    assert.equal((await fetch(origin + '/api/v1/feeds/' + feed.id + '/refresh', {method:'POST'})).status, 200)
    browser = await chromium.launch({headless:true, executablePath:process.argv[i + 1], args:['--no-sandbox']})
    const page = await browser.newPage()
    await page.goto(origin)
    await page.getByRole('button', {name:'Zprávy',exact:true}).click()
    const row = page.locator('.mail-row').filter({hasText:'Česko a vítr'})
    await row.waitFor()
    await row.focus()
    let requests = 0, failReads = false
    await page.route('**/api/v1/articles?*', async route => {
      requests++
      if (failReads) await route.abort('failed'); else await route.continue()
    })
    await page.evaluate(() => { Object.defineProperty(document, 'hidden', {configurable:true, value:true}); Object.defineProperty(document, 'visibilityState', {configurable:true,value:'hidden'}); document.dispatchEvent(new Event('visibilitychange')) })
    await page.waitForTimeout(500)
    assert.equal(requests, 0, 'Hiding must not start a list request')
    failReads = true
    await page.evaluate(() => { Object.defineProperty(document, 'hidden', {configurable:true, value:false}); Object.defineProperty(document, 'visibilityState', {configurable:true,value:'visible'}); document.dispatchEvent(new Event('visibilitychange')) })
    await page.getByRole('alert').filter({hasText:'Poslední ověření:'}).waitFor()
    assert(await row.isVisible(), 'Last verified article should remain visible')
    assert(await row.evaluate(element => element === document.activeElement), 'Reading focus should remain on the article')
    failReads = false
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
    await page.getByRole('alert').filter({hasText:'Poslední ověření:'}).waitFor({state:'hidden'})
    assert(await row.isVisible())
    console.log(JSON.stringify({ok:true, hidden_requests:0, retained_article:true, retained_focus:true, error_has_last_check:true, recovered:true}))
  } finally { await browser?.close(); server.kill('SIGTERM'); rmSync(dir,{recursive:true,force:true}) }
}
main().catch(error => { console.error(error); process.exitCode=1 })
