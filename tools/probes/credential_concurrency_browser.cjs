#!/usr/bin/env node
// Two browser tabs against a disposable server and a blocked synthetic keyring.
const { chromium } = require('playwright')
const { spawn } = require('node:child_process')
const { mkdtempSync, rmSync } = require('node:fs')
const { tmpdir } = require('node:os')
const { join, resolve } = require('node:path')
const assert = require('node:assert/strict')

async function main() {
  const index = process.argv.indexOf('--chromium'), chrome = process.argv[index + 1]
  if (!process.argv.includes('--run-disposable-browser') || index < 0 || !chrome?.startsWith('/')) throw Error('Explicit disposable browser and Chromium required')
  const root = resolve(__dirname, '../..'), dir = mkdtempSync(join(tmpdir(), 'newsrs-credentials-race-'))
  const server = spawn(join(root, '.venv/bin/python'), [join(__dirname, 'credential_concurrency_server.py'), '--disposable-test-data', dir])
  let browser
  try {
    const origin = await new Promise((ok, fail) => {
      let out = ''; const timer = setTimeout(() => fail(Error('Server timeout')), 60000)
      server.stdout.on('data', chunk => { out += chunk; const line = out.split('\n')[0]; if (line.startsWith('http://127.0.0.1:')) { clearTimeout(timer); ok(line) } })
      server.stderr.on('data', chunk => process.stderr.write(chunk))
      server.on('exit', code => { clearTimeout(timer); fail(Error('Server exit ' + code)) })
    })
    browser = await chromium.launch({ headless:true, executablePath:chrome, args:['--no-sandbox'] })
    const context = await browser.newContext(), first = await context.newPage(), second = await context.newPage()
    for (const page of [first, second]) {
      await page.goto(origin)
      await page.getByRole('button', {name:'Nastavení',exact:true}).first().click()
    }
    const panel = page => page.locator('div.article-content').filter({has:page.getByRole('heading',{name:'OpenAI',exact:true})})
    const a = panel(first), b = panel(second), input = b.getByLabel('Přístupový klíč OpenAI')
    await first.evaluate(() => { const original = AbortSignal.timeout.bind(AbortSignal); AbortSignal.timeout = ms => original(ms === 60000 ? 700 : ms) })
    await a.getByLabel('Přístupový klíč OpenAI').fill('synthetic-first-key')
    await a.getByRole('button',{name:'Uložit klíč do systémové klíčenky'}).click()
    await first.waitForFunction(async () => (await (await fetch('/__test/credential-state')).json()).entered)
    await a.getByText('Čekání na klíčenku vypršelo.',{exact:false}).waitFor()
    await b.getByRole('button',{name:'Ověřit, zda je klíč uložen'}).click()
    await b.getByText('Jiná operace s klíčem tohoto poskytovatele stále probíhá.',{exact:false}).waitFor()
    await input.fill('synthetic-second-key')
    await b.getByRole('button',{name:'Uložit klíč do systémové klíčenky'}).click()
    await b.getByText('Výsledek změny není potvrzen;', {exact:false}).waitFor()
    assert.equal(await input.inputValue(), ''); assert.equal(await input.isDisabled(), true)
    await b.getByRole('button',{name:'Ověřit, zda je klíč uložen'}).click()
    await b.getByText('Jiná operace s klíčem tohoto poskytovatele stále probíhá.',{exact:false}).waitFor()
    assert.equal(await input.isDisabled(), true)
    assert.equal((await first.request.post(origin+'/__test/release-credential')).status(), 200)
    await first.waitForFunction(async () => { const state = await (await fetch('/__test/credential-state')).json(); return state.completed && !state.busy })
    await b.getByRole('button',{name:'Ověřit, zda je klíč uložen'}).click()
    await b.getByText('Klíč je uložen.',{exact:false}).waitFor({timeout:5000})
    assert.equal(await input.isDisabled(), false)
    assert.equal(await a.getByLabel('Přístupový klíč OpenAI').isDisabled(), true)
    await a.getByRole('button',{name:'Ověřit, zda je klíč uložen'}).click()
    await a.getByText('Klíč je uložen.',{exact:false}).waitFor()
    console.log(JSON.stringify({ok:true,two_tabs:true,synthetic_keyring:true,first_request_timed_out:true,blocked_check:true,blocked_save:true,check_required_until_operation_finishes:true,each_tab_checks_independently:true,no_real_credentials:true}))
  } finally {
    if (browser) await browser.close()
    server.kill('SIGTERM')
    await new Promise(done => { if (server.exitCode !== null) return done(); server.once('exit', done); setTimeout(done, 5000) })
    rmSync(dir,{recursive:true,force:true})
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
